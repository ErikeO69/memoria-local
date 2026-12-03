import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ai import analysis_engine as eng, jobs, worker
from ai.model_manager import ModelManager, ModelNotAllowed
from ai.ollama_client import AIUnavailable, OllamaClient, extract_json
from ai.resources import ResourceGuard, ResourceLow, snapshot
from ai.store import AIStore, open_readonly
from core import verifier
from core.analyzer import run_analysis
from core.importer import Importer
from database import db
from tests.fake_ollama import FakeOllama, Truncated
from tests.helpers import chatgpt_custom

ROOT = Path(__file__).resolve().parent.parent
T = 1723286400.0
MSGS = [("user", "hola", T), ("user", "una persona dejó de consumir cristal en marzo de 2024", T + 60), ("assistant", "ok", T + 90),
        ("user", "hola otra vez", T + 86400 * 3), ("user", "una persona dejó de consumir cristal en abril de 2024", T + 86400 * 3 + 60),
        ("user", "¿el cristal engancha?", T + 86400 * 6)]
RAPIDO, RAZON = "qwen3.5:4b", "huihui_ai/deepseek-r1-abliterated:8b"
OK_RAM = lambda: {"ram_free_gb": 10.0, "ram_total_gb": 15.4, "cpu_other_pct": 5.0}


def key_msg(payload, which=0):
    prompt = payload["messages"][-1]["content"]
    found = re.findall(r"\[M(\d+)\] USUARIO: (.*?) <- CLAVE", prompt)
    mid, text = found[which]
    return int(mid), text


def good_event(payload):
    mid, text = key_msg(payload)
    tipo = "pregunta" if text.endswith("?") else "relato_propio"
    return json.dumps({"tipo": tipo, "resumen": "resumen", "mensaje_id": mid, "cita_literal": text[:30],
                       "es_declaracion_personal": tipo == "relato_propio", "confianza": 0.8})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = self.tmp / "memoria.db"
        self.conn = db.connect(self.path)
        Importer(self.conn, originals_dir=self.tmp / "orig").import_file("c.json", chatgpt_custom(MSGS))
        run_analysis(self.conn)
        self.ro, self.store = open_readonly(self.path), AIStore(self.tmp / "ai.db")
        self.server = FakeOllama(good_event)
        self.addCleanup(self.server.close)
        self.client = OllamaClient(self.server.url)
        self.guard = ResourceGuard(OK_RAM)
        self.manager = ModelManager(self.client, {"rapido": RAPIDO, "razonamiento": RAZON}, self.guard)
        self.ids = [r["id"] for r in self.conn.execute("SELECT id FROM events ORDER BY id")]

    def run_job(self, plan, **kw):
        jid = jobs.create_from_plan(self.store, {"rapido": RAPIDO, "razonamiento": RAZON}, plan)
        return jid, worker.run_job(jid, self.ro, self.store, self.client, self.manager, **kw)

    def statuses(self):
        return [r["status"] for r in self.conn.execute("SELECT status FROM events ORDER BY id")]


class TestClient(unittest.TestCase):
    def test_chat_stream_think_and_json(self):
        s = FakeOllama(lambda p: '<think>pienso mucho</think>```json\n{"a": 1}\n```')
        self.addCleanup(s.close)
        c = OllamaClient(s.url)
        r = c.chat(RAPIDO, [{"role": "user", "content": "x"}], json_mode=False)
        self.assertEqual(extract_json(r.text), {"a": 1})
        self.assertAlmostEqual(r.tokens_per_s, 10.0)
        opts = s.calls[0]["options"]
        self.assertEqual((opts["num_ctx"], s.calls[0]["keep_alive"]), (4096, "2m"))
        self.assertEqual([m["name"] for m in c.list_models()][0], RAPIDO)

    def test_only_local_urls_and_unreachable(self):
        with self.assertRaises(AIUnavailable):
            OllamaClient("http://example.com:11434")
        with self.assertRaises(AIUnavailable):
            OllamaClient("http://127.0.0.1:9").list_models()

    def test_stop_mid_generation_and_truncation(self):
        s = FakeOllama(lambda p: "x" * 400, chunk_delay=0.02)
        self.addCleanup(s.close)
        n = [0]

        def stop():
            n[0] += 1
            return n[0] > 3
        r = OllamaClient(s.url).chat(RAPIDO, [{"role": "user", "content": "x"}], should_stop=stop)
        self.assertTrue(r.stopped)
        self.assertLess(len(r.text), 400)
        s2 = FakeOllama(lambda p: Truncated("{"))
        self.addCleanup(s2.close)
        self.assertTrue(OllamaClient(s2.url).chat(RAPIDO, [{"role": "user", "content": "x"}]).truncated)

    def test_think_unsupported_retries_without_it(self):
        def responder(p):
            return (400, "model does not support think") if "think" in p else '{"ok": true}'
        s = FakeOllama(responder)
        self.addCleanup(s.close)
        r = OllamaClient(s.url, think_off=True).chat(RAPIDO, [{"role": "user", "content": "x"}])
        self.assertEqual(json.loads(r.text), {"ok": True})


class TestSafety(Base):
    def test_main_db_is_physically_read_only_for_the_ai(self):
        with self.assertRaises(sqlite3.OperationalError):
            self.ro.execute("UPDATE events SET status='confirmado'")
        self.assertEqual(set(self.statuses()), {"pendiente"})

    def test_verify_ref_requires_right_id_and_literal_quote(self):
        msgs = {1: "Una persona dejó de consumir cristal en marzo", 2: "otra cosa distinta aquí"}
        self.assertTrue(eng.verify_ref("una persona dejó de consumir cristal", 1, msgs))
        self.assertTrue(eng.verify_ref("DEJO de consumir…en marzo", "1", msgs))
        self.assertFalse(eng.verify_ref("una persona dejó de consumir cristal", 2, msgs))      # id equivocado
        self.assertFalse(eng.verify_ref("una persona dejó de fumar cristal", 1, msgs))          # inventada
        self.assertFalse(eng.verify_ref("dejé", 1, msgs))                           # demasiado corta
        self.assertFalse(eng.verify_ref("dejó de consumir", 99, msgs))              # id ausente

    def test_coder_model_and_unknown_roles_are_refused(self):
        m = ModelManager(self.client, {"rapido": "qwen2.5-coder:7b", "razonamiento": RAZON}, self.guard)
        with self.assertRaises(ModelNotAllowed):
            m.activate("rapido")
        with self.assertRaises(ModelNotAllowed):
            self.manager.activate("programacion")


class TestEventJob(Base):
    def test_valid_judgments_saved_model_unloaded_and_events_untouched(self):
        plan = jobs.plan_event_job(self.ro, self.store, RAPIDO, limit=20)
        self.assertEqual(len(plan["items"]), 3)
        jid, final = self.run_job(plan)
        self.assertEqual(final, "completado")
        job = self.store.job(jid)
        self.assertEqual((job["done"], job["judged"], job["rejected"]), (3, 3, 0))
        self.assertEqual(self.server.loaded, [])                      # modelo descargado al terminar
        self.assertEqual(set(self.statuses()), {"pendiente"})         # la IA no cambia estados
        hints = self.store.event_hints(self.ids)
        self.assertEqual(sorted(h["tipo"] for h in hints.values()), ["pregunta", "relato_propio", "relato_propio"])
        self.assertEqual(sorted({h["sugerencia"] for h in hints.values()}), ["Declarado", "Descartar/Hipótesis"])
        self.assertTrue(all(c["options"]["num_ctx"] == 4096 for c in self.server.calls))
        self.assertTrue(all(len(c["messages"][-1]["content"]) < 4000 for c in self.server.calls))  # solo fragmentos

    def test_invented_quote_is_rejected_and_never_shown(self):
        self.server.responder = lambda p: json.dumps({"tipo": "relato_propio", "resumen": "x", "mensaje_id": key_msg(p)[0],
                                                       "cita_literal": "frase totalmente inventada por el modelo",
                                                       "es_declaracion_personal": True, "confianza": 0.9})
        jid, _ = self.run_job(jobs.plan_event_job(self.ro, self.store, RAPIDO))
        self.assertEqual(self.store.job(jid)["rejected"], 3)
        self.assertEqual(self.store.event_hints(self.ids), {})

    def test_broken_json_retries_once_then_errors(self):
        self.server.responder = lambda p: "esto no es json"
        jid, _ = self.run_job(jobs.plan_event_job(self.ro, self.store, RAPIDO, limit=1))
        self.assertEqual(self.store.job(jid)["errors"], 1)
        self.assertEqual(len(self.server.calls), 2)

    def test_cache_avoids_repeating_calls(self):
        self.run_job(jobs.plan_event_job(self.ro, self.store, RAPIDO))
        calls = len(self.server.calls)
        jid, _ = self.run_job({"kind": "eventos", "role": "rapido", "items": self.ids, "est": 0})
        self.assertEqual(len(self.server.calls), calls)
        self.assertEqual(self.store.job(jid)["cached"], 3)

    def test_plan_has_estimate_and_never_autostarts(self):
        plan = jobs.plan_event_job(self.ro, self.store, RAPIDO)
        self.assertGreater(plan["est"], 0)
        self.assertEqual(self.server.calls, [])
        jid = jobs.create_from_plan(self.store, {"rapido": RAPIDO}, plan)
        self.assertEqual(self.store.job(jid)["status"], "lista")

    def test_pause_resume_and_stop(self):
        jid = jobs.create_from_plan(self.store, {"rapido": RAPIDO}, jobs.plan_event_job(self.ro, self.store, RAPIDO))
        self.store.conn.execute("UPDATE ai_jobs SET control='pausar' WHERE id=?", (jid,)); self.store.conn.commit()
        # el trabajador reinicia 'control' al arrancar: simulamos pausa pidiéndola durante la primera llamada
        calls = []

        def responder(p):
            calls.append(1)
            if len(calls) == 1:
                self.store.conn.execute("UPDATE ai_jobs SET control='pausar' WHERE id=?", (jid,)); self.store.conn.commit()
            return good_event(p)
        self.server.responder = responder
        self.assertEqual(worker.run_job(jid, self.ro, self.store, self.client, self.manager), "pausado")
        self.assertEqual((self.store.job(jid)["done"], self.server.loaded), (1, []))   # liberó RAM al pausar
        self.assertEqual(worker.run_job(jid, self.ro, self.store, self.client, self.manager), "completado")
        self.assertEqual(self.store.job(jid)["done"], 3)
        self.assertEqual(len(calls), 3)                                                # no repitió el primero

    def test_stop_discards_partial_item_and_unloads(self):
        jid2 = jobs.create_from_plan(self.store, {"rapido": RAPIDO}, {"kind": "eventos", "role": "rapido", "items": self.ids, "est": 0})
        self.server.responder = lambda p: (self.store.conn.execute("UPDATE ai_jobs SET control='detener' WHERE id=?", (jid2,)),
                                           self.store.conn.commit(), "{}")[2]
        self.assertEqual(worker.run_job(jid2, self.ro, self.store, self.client, self.manager), "detenido")
        self.assertEqual(self.server.loaded, [])
        self.assertLess(self.store.job(jid2)["done"], 3)

    def test_low_ram_pauses_instead_of_starting_and_midway(self):
        low = ResourceGuard(lambda: {"ram_free_gb": 2.0, "ram_total_gb": 15.4, "cpu_other_pct": 0})
        m = ModelManager(self.client, {"rapido": RAPIDO, "razonamiento": RAZON}, low)
        with self.assertRaises(ResourceLow):
            m.activate("rapido")
        jid = jobs.create_from_plan(self.store, {"rapido": RAPIDO}, jobs.plan_event_job(self.ro, self.store, RAPIDO))
        self.assertEqual(worker.run_job(jid, self.ro, self.store, self.client, m), "pausado")
        self.assertIn("RAM", self.store.job(jid)["message"])
        self.assertEqual(self.server.calls, [])
        snaps = iter([{"ram_free_gb": 10, "ram_total_gb": 15, "cpu_other_pct": 0}] * 3 + [{"ram_free_gb": 1.0, "ram_total_gb": 15, "cpu_other_pct": 0}] * 50)
        m2 = ModelManager(self.client, {"rapido": RAPIDO, "razonamiento": RAZON}, ResourceGuard(lambda: next(snaps)))
        jid2 = jobs.create_from_plan(self.store, {"rapido": RAPIDO}, {"kind": "eventos", "role": "rapido", "items": self.ids, "est": 0})
        self.assertEqual(worker.run_job(jid2, self.ro, self.store, self.client, m2), "pausado")
        self.assertLess(self.store.job(jid2)["done"], 3)

    def test_cpu_saturation_by_other_apps_pauses(self):
        g = ResourceGuard(lambda: {"ram_free_gb": 10, "ram_total_gb": 15, "cpu_other_pct": 97}, cpu_strikes=3)
        self.assertEqual([g.check()[0] for _ in range(3)], [True, True, False])

    def test_server_down_marks_job_error_and_never_hangs(self):
        self.server.close()
        jid = jobs.create_from_plan(self.store, {"rapido": RAPIDO}, {"kind": "eventos", "role": "rapido", "items": self.ids, "est": 0})
        self.assertEqual(worker.run_job(jid, self.ro, self.store, self.client, self.manager), "error")
        self.assertIn("conectar", self.store.job(jid)["message"])

    def test_lock_allows_only_one_worker(self):
        self.assertTrue(self.store.acquire_lock(12345 if not snapshot() else __import__("os").getpid()))
        import os
        self.assertTrue(self.store.acquire_lock(os.getpid()))            # el mismo proceso
        self.assertFalse(self.store.acquire_lock(os.getppid()))          # otro proceso vivo
        self.store.release_lock(os.getpid())


class TestRelationsJob(Base):
    def pair_responder(self, honest=True):
        def f(p):
            if "Acontecimiento A" not in p["messages"][-1]["content"]:
                return good_event(p)
            a, b = key_msg(p, 0), key_msg(p, 1)
            return "<think>comparo fechas…</think>" + json.dumps({
                "relacion": "contradice", "razon": "Marzo contra abril para el mismo hecho.",
                "mensaje_id_a": a[0], "cita_a": a[1][:25] if honest else "cita inventada que no existe en A",
                "mensaje_id_b": b[0], "cita_b": b[1][:25]})
        return f

    def test_one_model_at_a_time_across_roles_and_candidates_prioritize_clashes(self):
        self.run_job(jobs.plan_event_job(self.ro, self.store, RAPIDO))
        plan = jobs.plan_relation_job(self.ro, self.store, cap=5)
        self.assertTrue(plan["items"][0]["motivo"].startswith("fechas del hecho distintas"))
        self.server.responder = self.pair_responder()
        jid, final = self.run_job(plan)
        self.assertEqual(final, "completado")
        self.assertEqual(self.server.max_loaded, 1)                      # nunca dos modelos a la vez
        self.assertEqual(self.server.loaded, [])
        self.assertIn(RAZON, [c["model"] for c in self.server.calls])
        link = self.store.links()[0]
        self.assertEqual((link["status"], link["relation"]), ("propuesta", "contradice"))
        self.assertTrue(link["quote_a"] and link["quote_b"])
        self.assertEqual(set(self.statuses()), {"pendiente"})            # solo se propuso

    def test_unverifiable_quotes_create_no_link(self):
        self.server.responder = self.pair_responder(honest=False)
        jid, _ = self.run_job(jobs.plan_relation_job(self.ro, self.store))
        self.assertEqual(self.store.links(), [])
        self.assertEqual(self.store.job(jid)["rejected"], 1)

    def test_accept_and_reject_are_human_actions_that_keep_both_versions(self):
        self.server.responder = self.pair_responder()
        self.run_job(jobs.plan_relation_job(self.ro, self.store))
        link = self.store.links()[0]
        eng.resolve_link(self.conn, self.store, link["id"], accept=True)
        a, b = link["event_a"], link["event_b"]
        st = {r["id"]: r["status"] for r in self.conn.execute("SELECT id, status FROM events")}
        self.assertEqual((st[a], st[b]), ("contradictorio", "contradictorio"))
        self.assertEqual(len(verifier.event_detail(self.conn, a)["dates"]), 1)    # no se borró ni eligió fecha
        self.assertEqual(len(verifier.event_detail(self.conn, b)["dates"]), 1)
        self.assertEqual(self.store.links("aceptada")[0]["id"], link["id"])

    def test_reasoning_truncation_is_reported_not_retried(self):
        self.server.responder = lambda p: Truncated("<think>" + "pensando " * 50)
        jid, _ = self.run_job(jobs.plan_relation_job(self.ro, self.store))
        j = self.store.job(jid)
        self.assertEqual((j["errors"], len(self.server.calls)), (1, 1))

    def test_relation_plan_is_capped_and_estimated_slow(self):
        plan = jobs.plan_relation_job(self.ro, self.store, cap=1)
        self.assertEqual(len(plan["items"]), 1)
        self.assertGreater(plan["est"], 300)                                       # DeepSeek: minutos por par


class TestVocabJob(Base):
    def test_vocab_verdicts_require_a_real_example_id(self):
        words = [{"palabra": "crico", "ejemplos": [{"message_id": 7, "fecha": "", "texto": "una persona se fumó un crico"}]},
                 {"palabra": "pan", "ejemplos": [{"message_id": 8, "fecha": "", "texto": "compré pan"}]}]

        def responder(p):
            text = p["messages"][-1]["content"]
            mid = 7 if "crico" in text.split("candidata")[1][:20] else 999
            return json.dumps({"veredicto": "probable", "significado": "droga", "mensaje_id": mid, "razon": "contexto"})
        self.server.responder = responder
        jid, _ = self.run_job(jobs.plan_vocab_job(self.store, "cristal", words))
        j = self.store.job(jid)
        self.assertEqual((j["judged"], j["rejected"]), (1, 1))


class TestSubprocess(Base):
    def test_worker_runs_as_separate_process(self):
        db.set_setting(self.conn, "ai_url", self.server.url)
        db.set_setting(self.conn, "ai_min_free_gb", "0.01")
        db.set_setting(self.conn, "ai_ram_margin_gb", "0.01")   # la prueba no depende de la RAM del equipo
        jid = jobs.create_from_plan(self.store, {"rapido": RAPIDO}, jobs.plan_event_job(self.ro, self.store, RAPIDO))
        p = subprocess.run([sys.executable, "-m", "ai.worker", "--db", str(self.path), "--ai-db", str(self.tmp / "ai.db"), str(jid)],
                           cwd=ROOT, capture_output=True, text=True, timeout=90)
        self.assertEqual(p.returncode, 0, p.stderr)
        job = AIStore(self.tmp / "ai.db").job(jid)
        self.assertEqual((job["status"], job["done"]), ("completado", 3))
        self.assertEqual(self.server.loaded, [])


if __name__ == "__main__":
    unittest.main()
