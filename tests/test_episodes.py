import json
import re
import unittest

from ai import analysis_engine as eng, jobs, worker
from core import verifier
from core.importer import delete_source
from tests.test_ai import RAPIDO, RAZON, T, Base

EP = [("user", "una persona fumó cristal con un primo en la azotea y sintió mucha ansiedad después", T),
      ("user", "otra vez una persona recordó la noche en la azotea con un primo; el cristal le dio ansiedad", T + 86400 * 3),
      ("user", "una persona compró mota en la tienda de la esquina para el fin de semana", T + 86400 * 6),
      ("user", "una persona lleva semanas sin tocar nada y quiere ir a una clínica", T + 86400 * 9)]


def episode_responder(honest=True, same=True, mapping_ok=True):
    def f(p):
        body = p["messages"][-1]["content"]
        if "podrían contar el MISMO episodio" not in body:
            return "{}"
        versiones = []
        for blk in body.split("EVENTO ")[1:]:
            eid = int(blk.split(" ", 1)[0])
            mid, text = re.search(r"\[M(\d+)\] USUARIO: (.*?) <- CLAVE", blk).groups()
            versiones.append({"evento": eid if mapping_ok else eid + 999, "mensaje_id": int(mid),
                              "cita": text[:28] if honest else "cita que el modelo se inventó por completo"})
        return json.dumps({"mismo_episodio": same, "tema": "efectos", "titulo": "La noche de la azotea",
                           "resumen": "Cuenta que una persona consumió con un primo en la azotea y sintió ansiedad.",
                           "periodo_texto": "no se dice", "diferencias": "", "versiones": versiones})
    return f


class TestEpisodes(Base):
    CORPUS = EP

    def test_candidate_groups_pairs_similar_stories_only(self):
        groups = eng.candidate_groups(self.ro, self.store)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]["ids"]), 2)
        texts = [self.conn.execute("SELECT description FROM events WHERE id=?", (i,)).fetchone()[0] for i in groups[0]["ids"]]
        self.assertTrue(all("azotea" in t for t in texts))          # la de la mota no entra

    def test_valid_proposal_has_verified_quotes_for_two_events_and_changes_nothing(self):
        self.server.responder = episode_responder()
        plan = jobs.plan_episode_job(self.ro, self.store)
        jid, final = self.run_job(plan)
        self.assertEqual(final, "completado")
        self.assertEqual(self.server.calls[0]["model"], RAPIDO)      # el intérprete usa Qwen (modelo rápido)
        props = self.store.episode_proposals("propuesta")
        self.assertEqual(len(props), 1)
        self.assertEqual(len({r["event_id"] for r in props[0]["refs"]}), 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0], 0)   # aún nada en tus datos
        self.assertEqual(set(self.statuses()), {"pendiente"})
        self.assertEqual(self.server.loaded, [])
        self.assertEqual(jobs.plan_episode_job(self.ro, self.store)["items"], [])               # no repite la propuesta

    def test_invented_quotes_or_wrong_event_mapping_are_rejected(self):
        for kw, reason in (({"honest": False}, "citas_insuficientes"), ({"mapping_ok": False}, "citas_insuficientes")):
            self.store.conn.execute("DELETE FROM ai_judgments")      # sin caché entre variantes
            self.server.responder = episode_responder(**kw)
            ids = eng.candidate_groups(self.ro, self.store)[0]
            out = eng.judge_group(self.ro, self.store, self.client, RAPIDO, ids)
            self.assertEqual((out.status, out.reason), ("rejected", reason))
        self.assertEqual(self.store.episode_proposals(), [])

    def test_model_can_say_they_are_different_stories(self):
        self.server.responder = episode_responder(same=False)
        out = eng.judge_group(self.ro, self.store, self.client, RAPIDO, eng.candidate_groups(self.ro, self.store)[0])
        self.assertEqual((out.status, out.reason), ("judged", "no_agrupar"))
        self.assertEqual(self.store.episode_proposals(), [])

    def test_accept_is_a_human_action_and_keeps_quotes(self):
        self.server.responder = episode_responder()
        self.run_job(jobs.plan_episode_job(self.ro, self.store))
        pid = self.store.episode_proposals("propuesta")[0]["id"]
        eid = eng.accept_episode(self.conn, self.store, pid)
        members = self.conn.execute("SELECT event_id, quote, message_id FROM episode_members WHERE episode_id=?", (eid,)).fetchall()
        self.assertEqual(len(members), 2)
        self.assertTrue(all(m["quote"] and m["message_id"] for m in members))
        self.assertEqual(self.store.episode_proposal(pid)["status"], "aceptado")
        self.assertEqual(set(self.statuses()), {"pendiente"})        # aceptar el episodio no confirma sus acontecimientos
        with self.assertRaises(ValueError):
            eng.accept_episode(self.conn, self.store, pid)           # ya resuelta
        self.assertEqual(eng.candidate_groups(self.ro, self.store), [])

    def test_manual_episode_edit_and_delete_with_source(self):
        a, b = self.ids[0], self.ids[1]
        eid = verifier.create_episode(self.conn, "Mi título", "Mi resumen", [a, b], theme="efectos")
        verifier.update_episode(self.conn, eid, summary="Resumen corregido", notes="nota")
        self.assertEqual(self.conn.execute("SELECT summary, origin FROM episodes").fetchone()[:], ("Resumen corregido", "manual"))
        with self.assertRaises(ValueError):
            verifier.create_episode(self.conn, "x", "y", [a])
        delete_source(self.conn, self.conn.execute("SELECT id FROM sources").fetchone()[0])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0], 0)

    def test_selection_plans_for_tray(self):
        self.assertEqual(jobs.plan_event_job_from_ids(self.store, RAPIDO, self.ids, limit=2)["items"], self.ids[:2])
        pairs = jobs.plan_pair_job_from_ids(self.ro, self.store, self.ids[:3])
        self.assertEqual((pairs["role"], len(pairs["items"])), ("razonamiento", 3))
        grp = jobs.plan_manual_group_job(self.store, self.ids)
        self.assertEqual((grp["role"], grp["items"][0]["ids"]), ("interprete", self.ids[:5]))

    def test_interpreter_role_falls_back_to_fast_model_and_never_to_coder(self):
        from ai.model_manager import ModelManager, ModelNotAllowed
        m = ModelManager(self.client, {"rapido": RAPIDO, "razonamiento": RAZON}, self.guard)
        self.assertEqual(m.model_for("interprete"), RAPIDO)
        m2 = ModelManager(self.client, {"rapido": RAPIDO, "razonamiento": RAZON, "interprete": "qwen2.5-coder:7b"}, self.guard)
        with self.assertRaises(ModelNotAllowed):
            m2.model_for("interprete")
        self.assertEqual(worker.models_from({})["interprete"], worker.DEFAULT_MODELS["rapido"])


if __name__ == "__main__":
    unittest.main()
