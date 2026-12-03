import unittest

from core import extractor
from tests.helpers import WHATSAPP, chatgpt_export, make_importer


class TestChatGPT(unittest.TestCase):
    def test_active_branch_voice_and_roles(self):
        imp, conn = make_importer()
        r = imp.import_file("a.json", chatgpt_export())[0]
        self.assertEqual(r.origin, "chatgpt")
        rows = conn.execute("SELECT speaker,text,kind,on_active_branch,sent_at FROM messages ORDER BY on_active_branch DESC, seq").fetchall()
        self.assertEqual([(x["speaker"], x["on_active_branch"]) for x in rows],
                         [("user", 1), ("assistant", 1), ("user", 1), ("assistant", 0)])
        voice = [x for x in rows if x["kind"] == "voz"][0]
        self.assertEqual(voice["text"], "dicho por voz")
        self.assertTrue(rows[0]["sent_at"].endswith("Z"))
        self.assertEqual(r.off_branch, 1)
        self.assertEqual(r.omitted.get("rol_system"), 1)

    def test_system_and_empty_never_become_user_facts(self):
        imp, conn = make_importer()
        imp.import_file("a.json", chatgpt_export())
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages WHERE speaker NOT IN ('user','assistant')").fetchone()[0], 0)


class TestWhatsApp(unittest.TestCase):
    def parse(self, text=WHATSAPP, own=("Usuario",)):
        return extractor.parse_whatsapp(text.decode() if isinstance(text, bytes) else text, "Contacto", own)[0]

    def test_speakers_multiline_and_omissions(self):
        pc = self.parse()
        self.assertEqual([m.speaker for m in pc.messages], ["user", "contact", "contact"])
        self.assertEqual(pc.messages[1].text, "Sí, llego tarde\ny paso por pan")
        self.assertEqual(pc.omitted, {"sistema": 1, "multimedia_omitida": 1})

    def test_12h_clock_and_utc_conversion(self):
        pc = self.parse()
        # 5:05 p. m. en Ciudad de México (UTC-6 en 2026) = 23:05 UTC
        self.assertEqual(pc.messages[0].sent_at, "2026-09-27T23:05:00Z")
        # 12:10 a. m. = 00:10 local = 06:10 UTC
        self.assertEqual(pc.messages[2].sent_at, "2026-09-28T06:10:00Z")

    def test_date_order_detection(self):
        mdy = "1/13/2026, 10:00 - Contacto: hola\n"
        self.assertEqual(self.parse(mdy).messages[0].sent_at[:10], "2026-01-13")
        ambiguous = "1/2/2026, 10:00 - Contacto: hola\n"
        pc = self.parse(ambiguous)
        self.assertTrue(any("ambiguo" in w for w in pc.warnings))
        self.assertEqual(pc.messages[0].sent_at[:10], "2026-02-01")

    def test_ios_format_and_repeated_identical_messages(self):
        txt = "[27/09/2026, 17:05:10] Contacto: jaja\n[27/09/2026, 17:05:40] Contacto: jaja\n"
        pc = self.parse(txt)
        self.assertEqual(len(pc.messages), 2)
        self.assertEqual(len({m.dedupe_key for m in pc.messages}), 2)

    def test_warns_when_own_name_missing(self):
        self.assertTrue(any("nombre propio" in w for w in self.parse(own=()).warnings))


class TestNotesAndEmail(unittest.TestCase):
    def test_note_has_no_invented_date(self):
        imp, conn = make_importer()
        imp.import_file("nota.txt", "Recuerdo que fue en marzo.".encode())
        row = conn.execute("SELECT sent_at, speaker, modality FROM messages").fetchone()
        self.assertIsNone(row["sent_at"])
        self.assertEqual((row["speaker"], row["modality"]), ("user", "nota_propia"))

    def test_eml_and_mbox(self):
        eml = (b"From: Yo <yo@example.com>\nTo: yo@example.com\nSubject: Nota 1\n"
               b"Date: Tue, 10 Sep 2024 10:00:00 -0600\nMessage-ID: <a1@x>\n"
               b"Content-Type: text/plain; charset=utf-8\n\nTexto de la nota\n")
        imp, conn = make_importer()
        r = imp.import_file("n.eml", eml)[0]
        self.assertEqual(r.origin, "email")
        row = conn.execute("SELECT speaker, sent_at, text FROM messages").fetchone()
        self.assertEqual(row["speaker"], "user")
        self.assertEqual(row["sent_at"], "2024-09-10T16:00:00Z")
        mbox = b"From MAILER-DAEMON Mon Sep 10 2024\n" + eml.replace(b"a1@x", b"a2@x") + b"\n"
        r2 = imp.import_file("notas.mbox", mbox)[0]
        self.assertEqual(r2.messages, 1)


class TestModality(unittest.TestCase):
    def test_pasted_text_and_question(self):
        from core.normalizer import classify_modality as c
        self.assertEqual(c("x" * 2000, "user"), "texto_pegado")
        self.assertEqual(c("¿Qué hago?", "user"), "pregunta")
        self.assertEqual(c("Una persona dejó de consumir", "user"), "indeterminado")
        self.assertEqual(c("lo que sea", "assistant"), "no_aplica")


if __name__ == "__main__":
    unittest.main()
