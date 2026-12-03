import unittest

from core.importer import delete_source
from tests.helpers import WHATSAPP, chatgpt_export, make_importer, make_zip


class TestImporter(unittest.TestCase):
    def test_duplicate_by_hash_even_with_other_name(self):
        imp, conn = make_importer()
        r1 = imp.import_file("a.json", chatgpt_export())
        r2 = imp.import_file("copia.json", chatgpt_export())
        self.assertEqual(r1[0].status, "importado")
        self.assertEqual(r2[0].status, "duplicado")

    def test_reimport_updated_export_only_adds_new_messages(self):
        imp, conn = make_importer()
        imp.import_file("a.json", chatgpt_export())
        r = imp.import_file("b.json", chatgpt_export(extra_msg=True))[0]
        self.assertEqual(r.messages, 1)
        self.assertGreaterEqual(r.duplicates, 3)
        total = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        self.assertEqual(total, 5)  # 3 activos + 1 alterno + 1 nuevo

    def test_zip_whatsapp_and_media_skipped(self):
        imp, conn = make_importer()
        z = make_zip({"Chat de WhatsApp con Contacto.txt": WHATSAPP, "IMG-1.jpg": b"x", "__MACOSX/x": b"x"})
        reports = imp.import_file("export.zip", z)
        self.assertEqual(reports[0].status, "contenedor")
        self.assertEqual(reports[0].omitted.get("multimedia"), 1)
        self.assertEqual(reports[1].origin, "whatsapp")
        self.assertEqual(reports[1].messages, 3)

    def test_zip_slip_path_is_skipped(self):
        imp, _ = make_importer()
        reports = imp.import_file("mal.zip", make_zip({"../../evil.txt": b"x"}))
        self.assertTrue(any("insegura" in w for w in reports[0].warnings))
        self.assertEqual(len(reports), 1)

    def test_bad_json_registers_error_without_crashing_batch(self):
        imp, conn = make_importer()
        reports = imp.import_file("roto.json", b"{no es json")
        self.assertEqual(reports[0].status, "error")
        self.assertEqual(conn.execute("SELECT status FROM sources").fetchone()[0], "error")
        self.assertEqual(imp.import_file("ok.json", chatgpt_export())[0].status, "importado")

    def test_unrecognized_json_structure(self):
        imp, _ = make_importer()
        r = imp.import_file("x.json", b'[{"foo": 1}]')[0]
        self.assertEqual(r.status, "error")
        self.assertIn("no reconocida", r.detail)

    def test_delete_source_removes_derived_data_and_index(self):
        imp, conn = make_importer()
        imp.import_file("a.json", chatgpt_export())
        sid = conn.execute("SELECT id FROM sources").fetchone()[0]
        delete_source(conn, sid)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages_fts WHERE messages_fts MATCH 'prueba'").fetchone()[0], 0)

    def test_later_formats_are_reported_not_crashed(self):
        imp, _ = make_importer()
        self.assertEqual(imp.import_file("a.pdf", b"%PDF")[0].status, "omitido")

    def test_fts_search_ignores_accents(self):
        imp, conn = make_importer()
        imp.import_file("a.json", chatgpt_export())
        n = conn.execute("SELECT COUNT(*) FROM messages_fts WHERE messages_fts MATCH 'respuesta'").fetchone()[0]
        self.assertEqual(n, 2)


if __name__ == "__main__":
    unittest.main()
