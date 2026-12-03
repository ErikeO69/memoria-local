import unittest

from core import classifier, timeline, verifier
from core.analyzer import run_analysis
from core.importer import delete_source
from core.normalizer import fold
from tests.helpers import chatgpt_custom, make_importer

T0 = 1723286400.0  # 2024-08-10 UTC


def setup(msgs):
    imp, conn = make_importer()
    imp.import_file("c.json", chatgpt_custom(msgs))
    return imp, conn


class TestClassifier(unittest.TestCase):
    def test_accent_case_and_word_boundaries(self):
        imp, conn = make_importer()
        classifier.ensure_seed(conn)
        ms = classifier.build_matchers(conn)
        hit = lambda t: classifier.match_text(fold(t), ms)
        self.assertIn("consumo", hit("Se detectó CRISTAL ayer"))
        self.assertIn("consumo", hit("la cocaina"))
        self.assertNotIn("consumo", hit("mi metáfora favorita"))             # 'meta' no coincide dentro de otra palabra
        terms = [t for t, _, _ in hit("metanfetamina")["consumo"]]
        self.assertEqual(terms, ["metanfetamina"])
        self.assertIn("recuperacion", hit("una persona busca internamiento y dejar la droga"))

    def test_seed_contains_user_vocabulary_and_base_is_inactive(self):
        imp, conn = make_importer()
        classifier.ensure_seed(conn)
        n = conn.execute("SELECT COUNT(*) FROM keywords WHERE source='usuario' AND active=1").fetchone()[0]
        self.assertGreaterEqual(n, 40)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM keywords WHERE source='base' AND active=1").fetchone()[0], 0)


class TestAnalyzer(unittest.TestCase):
    MSGS = [("user", "Una persona lleva meses con el cristal, empezó en 2022", T0),
            ("assistant", "El cristal es muy dañino, la recaída es común", T0 + 10),
            ("user", "hace varios meses una persona intentó dejar la droga", T0 + 20),
            ("user", "x " * 1000 + "cristal marihuana", T0 + 30),          # texto pegado: se excluye
            ("user", "Hoy comí tacos", T0 + 40)]

    def test_only_user_messages_and_pasted_text_excluded(self):
        imp, conn = setup(self.MSGS)
        s = run_analysis(conn)
        self.assertEqual(s.scanned, 3)                  # el pegado no se escanea
        mids = {r[0] for r in conn.execute("SELECT message_id FROM event_sources")}
        roles = {conn.execute("SELECT speaker FROM messages WHERE id=?", (m,)).fetchone()[0] for m in mids}
        self.assertEqual(roles, {"user"})
        self.assertTrue(all(e["status"] == "pendiente" for e in conn.execute("SELECT status FROM events")))

    def test_contact_messages_in_whatsapp_are_not_analyzed(self):
        imp, conn = make_importer(own_names=("Usuario",))
        imp.import_file("Chat de WhatsApp con Contacto.txt",
                        "1/9/2026, 10:00 - Contacto: una persona vende cristal\n1/9/2026, 10:01 - Usuario: no consumo nada\n".encode())
        run_analysis(conn)
        texts = [r[0] for r in conn.execute("SELECT m.text FROM event_sources es JOIN messages m ON m.id=es.message_id")]
        self.assertEqual(texts, ["no consumo nada"])

    def test_idempotent_and_reviewed_events_are_protected(self):
        imp, conn = setup(self.MSGS)
        s1 = run_analysis(conn)
        total = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        s2 = run_analysis(conn)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], total)
        self.assertEqual((s2.events_new, s2.events_updated), (0, total))
        eid = conn.execute("SELECT id FROM events ORDER BY id").fetchone()[0]
        verifier.update_event(conn, eid, description="Texto corregido por Usuario")
        verifier.set_status(conn, eid, "confirmado")
        s3 = run_analysis(conn)
        self.assertEqual(s3.events_protected, 1)
        row = conn.execute("SELECT description, status FROM events WHERE id=?", (eid,)).fetchone()
        self.assertEqual((row["description"], row["status"]), ("Texto corregido por Usuario", "confirmado"))

    def test_dates_are_kept_as_versions_and_conflicts_flagged(self):
        imp, conn = setup([("user", "una persona dejó de consumir cristal en marzo y también dijo que fue en abril de 2024", T0)])
        run_analysis(conn)
        row = timeline.build_timeline(conn)[0]
        self.assertEqual(row["versiones"], 2)
        self.assertTrue(row["fecha_tipo"] == "hecho")

    def test_event_without_fact_date_is_marked_as_mention_not_invented(self):
        imp, conn = setup([("user", "una persona se siente mal por el cristal", T0)])
        run_analysis(conn)
        row = timeline.build_timeline(conn)[0]
        self.assertEqual(row["fecha_tipo"], "mención")
        self.assertEqual(row["desde"], "2024-08-10")

    def test_note_without_date_has_no_date_at_all(self):
        imp, conn = make_importer()
        imp.import_file("nota.txt", "Una persona fumó mota en marzo, no recuerda el año.".encode())
        run_analysis(conn)
        row = timeline.build_timeline(conn)[0]
        self.assertEqual(row["fecha_tipo"], "sin fecha")
        self.assertIsNone(row["desde"])
        self.assertIn("año desconocido", row["fechas"])

    def test_deactivated_keyword_removes_only_pending_events(self):
        imp, conn = setup([("user", "una persona probó la mota", T0), ("user", "una persona tomó cristal", T0 + 86400 * 3)])
        run_analysis(conn)
        ids = [r[0] for r in conn.execute("SELECT id FROM events ORDER BY id")]
        verifier.set_status(conn, ids[0], "declarado")
        conn.execute("UPDATE keywords SET active=0 WHERE category_key='consumo'")
        s = run_analysis(conn)
        left = [r[0] for r in conn.execute("SELECT id FROM events")]
        self.assertEqual(left, [ids[0]])
        self.assertEqual(s.events_removed, 1)

    def test_delete_source_removes_events(self):
        imp, conn = setup(self.MSGS)
        run_analysis(conn)
        delete_source(conn, conn.execute("SELECT id FROM sources").fetchone()[0])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)


class TestVerifier(unittest.TestCase):
    def make(self):
        imp, conn = setup([("user", "hola", T0 - 5), ("user", "una persona consumió cristal en marzo", T0), ("assistant", "ok", T0 + 5)])
        run_analysis(conn)
        return conn, conn.execute("SELECT id FROM events").fetchone()[0]

    def test_status_change_is_logged_and_validated(self):
        conn, eid = self.make()
        verifier.set_status(conn, eid, "hipotesis", "revisar")
        d = verifier.event_detail(conn, eid)
        self.assertEqual(d["event"]["status"], "hipotesis")
        self.assertEqual((d["reviews"][0]["old_status"], d["reviews"][0]["new_status"]), ("pendiente", "hipotesis"))
        with self.assertRaises(ValueError):
            verifier.set_status(conn, eid, "inventado")

    def test_context_returns_neighbor_messages(self):
        conn, eid = self.make()
        ctx = verifier.event_detail(conn, eid)["sources"][0]["context"]
        self.assertEqual([c["text"] for c in ctx], ["hola", "una persona consumió cristal en marzo", "ok"])

    def test_manual_date_and_removal(self):
        conn, eid = self.make()
        verifier.add_date(conn, eid, "2024-03-15", None, "exacta")
        dates = verifier.event_detail(conn, eid)["dates"]
        manual = [d for d in dates if d["source"] == "manual"][0]
        verifier.remove_date(conn, manual["id"])
        self.assertFalse([d for d in verifier.event_detail(conn, eid)["dates"] if d["source"] == "manual"])

    def test_bulk_and_manual_event(self):
        conn, eid = self.make()
        self.assertEqual(verifier.bulk_set_status(conn, [eid], "descartado"), 1)
        mid = verifier.create_manual_event(conn, "Una persona ingresó a una clínica", "recuperacion", date_from="2026-10-01")
        self.assertEqual(timeline.build_timeline(conn, statuses=["declarado"])[0]["id"], mid)


if __name__ == "__main__":
    unittest.main()
