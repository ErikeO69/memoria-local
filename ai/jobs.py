"""Planes de trabajo: vista previa con tiempo estimado. Nada arranca solo."""
import json

from ai import prompts
from ai.analysis_engine import candidate_pairs

DEFAULT_TPS = {"rapido": 6.0, "razonamiento": 3.0}   # tokens/s supuestos en CPU hasta medir los reales
PROMPT_TOKENS = {"evento": 900, "vocab": 400, "relacion": 1300}
OUT_TOKENS = {"evento": 120, "vocab": 80, "relacion": 1500}   # DeepSeek "piensa" antes de responder
INGEST_TPS = 40.0                                              # lectura del prompt en CPU (estimación)


def estimate_seconds(kind: str, role: str, n: int, tps: float = None) -> float:
    tps = tps or DEFAULT_TPS[role]
    return n * (PROMPT_TOKENS[kind] / INGEST_TPS + OUT_TOKENS[kind] / tps)


def fmt_eta(seconds: float) -> str:
    m = int(round(seconds / 60))
    return f"~{m} min" if m < 90 else f"~{m / 60:.1f} h"


def plan_event_job(conn, store, model, limit=20) -> dict:
    done = store.judged_ids("evento", model, prompts.PROMPT_VERSION)
    ids = [r["id"] for r in conn.execute("SELECT id FROM events WHERE status='pendiente' ORDER BY confidence DESC, id")
           if str(r["id"]) not in done][:limit]
    return {"kind": "eventos", "role": "rapido", "items": ids,
            "est": estimate_seconds("evento", "rapido", len(ids), store.avg_tokens_per_s("rapido"))}


def plan_relation_job(conn, store, category=None, cap=5) -> dict:
    pairs = candidate_pairs(conn, category, cap)
    return {"kind": "relaciones", "role": "razonamiento", "items": pairs,
            "est": estimate_seconds("relacion", "razonamiento", len(pairs), store.avg_tokens_per_s("razonamiento"))}


def plan_vocab_job(store, seed, words, limit=20) -> dict:
    items = [{"semilla": seed, "palabra": w["palabra"], "ejemplos": w.get("ejemplos", [])} for w in words[:limit]]
    return {"kind": "vocabulario", "role": "rapido", "items": items,
            "est": estimate_seconds("vocab", "rapido", len(items), store.avg_tokens_per_s("rapido"))}


def create_from_plan(store, manager_models: dict, plan: dict, params: dict = None) -> int:
    model = manager_models[plan["role"]]
    return store.create_job(plan["kind"], plan["role"], model, params or {}, plan["items"], plan["est"])
