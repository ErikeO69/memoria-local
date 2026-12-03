import random
import unittest

from core import classifier, discovery
from tests.helpers import chatgpt_custom, make_importer

TOPIC = ["ayer una persona se fumo {x} con un amigo", "una persona lleva dias sin {x} y se siente mal", "una persona compro {x} otra vez en la noche",
         "despues del {x} una persona sintio mucha ansiedad", "una persona se metio {x} toda la tarde", "una persona no puede dejar el {x}"]
NOISE = ["hoy una persona fue al super a comprar pan y leche", "la mama de una persona llamo para la comida", "hay que lavar la ropa manana",
         "una persona vio una pelicula con un amigo en la noche", "a una persona le duele la cabeza por el calor", "la escuela empieza el lunes",
         "una persona compro unos zapatos nuevos en el centro", "el hermano de una persona trabaja en una tienda"]


def corpus(seed=1):
    rnd, msgs, t = random.Random(seed), [], 1.7e9
    for _ in range(60):
        for x in ("cristal", "crico", "cristales", "kristal"):
            msgs.append(("user", rnd.choice(TOPIC).format(x=x), t)); t += 60
        for _ in range(3):
            msgs.append(("user", rnd.choice(NOISE), t)); t += 60
    msgs.append(("assistant", "el cristal con la piedra y el hielo es peligroso, piedra piedra piedra", t))
    return msgs


class TestDiscovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        imp, cls.conn = make_importer()
        imp.import_file("c.json", chatgpt_custom(corpus()))
        cls.res = discovery.discover(cls.conn, "consumo", seeds=["cristal"])
        cls.words = [w["palabra"] for w in cls.res.words]

    def test_finds_spelling_variants_and_slang_by_context(self):
        top = self.words[:6]
        for w in ("cristales", "kristal", "crico"):
            self.assertIn(w, top, self.words)

    def test_slang_found_even_without_similar_spelling(self):
        crico = [w for w in self.res.words if w["palabra"] == "crico"][0]
        self.assertLess(crico["parecido"], 0.72)       # no se parece en la escritura
        self.assertGreater(crico["contexto"], 0.3)     # pero sí en el contexto
        self.assertIn("contextos parecidos", crico["motivos"])

    def test_ignores_ai_messages_and_noise_words(self):
        self.assertNotIn("piedra", self.words)
        self.assertNotIn("hielo", self.words)
        for w in ("pan", "leche", "zapatos", "escuela"):
            self.assertNotIn(w, self.words)

    def test_known_keywords_and_seed_are_not_proposed(self):
        self.assertNotIn("cristal", self.words)

    def test_examples_contain_the_word(self):
        w = [w for w in self.res.words if w["palabra"] == "crico"][0]
        self.assertTrue(w["ejemplos"])
        self.assertTrue(all("crico" in e["texto"].lower() for e in w["ejemplos"]))

    def test_phrases_associated_with_topic(self):
        res = discovery.discover(self.conn, "consumo", seeds=["cristal", "crico", "cristales", "kristal"])
        self.assertTrue(any("metio" in p["frase"] or "fumo" in p["frase"] or "sin" in p["frase"] for p in res.phrases),
                        res.phrases)

    def test_add_discovered_creates_active_keyword_and_matches(self):
        imp, conn = make_importer()
        classifier.ensure_seed(conn)
        self.assertEqual(discovery.add_discovered(conn, "consumo", ["crico", "crico", " "]), 1)
        row = conn.execute("SELECT active, source FROM keywords WHERE term='crico'").fetchone()
        self.assertEqual((row["active"], row["source"]), (1, "descubierto"))
        ms = classifier.build_matchers(conn, {"consumo"})
        self.assertIn("consumo", classifier.match_text("una persona se metio crico", ms))

    def test_phonetic_and_missing_seed(self):
        self.assertEqual(discovery.phonetic("kristal"), discovery.phonetic("cristal"))
        res = discovery.discover(self.conn, "consumo", seeds=["palabrainexistente"])
        self.assertEqual(res.seeds_missing, ["palabrainexistente"])
        self.assertTrue(res.warnings)


if __name__ == "__main__":
    unittest.main()
