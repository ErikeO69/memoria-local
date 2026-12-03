"""Trabajador de IA: proceso aparte, un solo trabajo a la vez, con pausa, parada y descarga del modelo.

Uso:  python -m ai.worker --db storage/database/memoria.db --ai-db storage/database/ai.db <id_trabajo>
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from ai import analysis_engine as eng
from ai.model_manager import ModelManager, ModelNotAllowed
from ai.ollama_client import AIUnavailable, OllamaClient
from ai.resources import ResourceGuard, ResourceLow
from ai.store import AIStore, now, open_readonly

DEFAULT_MODELS = {"rapido": "qwen3.5:4b", "razonamiento": "huihui_ai/deepseek-r1-abliterated:8b"}


def load_settings(conn) -> dict:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}


def models_from(settings: dict) -> dict:
    return {"rapido": settings.get("ai_model_rapido") or DEFAULT_MODELS["rapido"],
            "razonamiento": settings.get("ai_model_razonamiento") or DEFAULT_MODELS["razonamiento"]}


def run_job(job_id, conn, store, client, manager, num_thread=None, batch_size=10) -> str:
    """Ejecuta (o reanuda) un trabajo. Devuelve el estado final."""
    job = store.job(job_id)
    items, kind = json.loads(job["items"]), job["kind"]
    batch_size = max(10, min(20, batch_size))
    store.update_job(job_id, status="en_curso", control="", pid=os.getpid(), message="",
                     started_at=job["started_at"] or now())
    try:
        model = manager.activate(job["role"])
    except ResourceLow as e:
        store.update_job(job_id, status="pausado", message=str(e))
        return "pausado"
    except (AIUnavailable, ModelNotAllowed) as e:
        store.update_job(job_id, status="error", message=str(e), finished_at=now())
        return "error"
    store.update_job(job_id, model=model)
    last_check, stop_flag = [0.0, False], None

    def should_stop():                       # consulta barata como máximo cada 0.5 s
        t = time.time()
        if t - last_check[0] > 0.5:
            last_check[0], last_check[1] = t, store.control(job_id) == "detener"
        return last_check[1]

    counters = {k: job[k] for k in ("judged", "rejected", "errors", "cached")}
    tps_values, i, final, message = [], job["done"], "completado", ""
    try:
        while i < len(items):
            for _ in range(batch_size):      # un lote = 10 a 20 llamadas seguidas con el modelo ya cargado
                if i >= len(items):
                    break
                ctrl = store.control(job_id)
                if ctrl in ("pausar", "detener"):
                    final = "pausado" if ctrl == "pausar" else "detenido"
                    raise StopIteration
                ok, reason = manager.guard.check()
                if not ok:
                    final, message = "pausado", reason
                    raise StopIteration
                item = items[i]
                if kind == "eventos":
                    out = eng.judge_event(conn, store, client, model, int(item), should_stop, num_thread)
                elif kind == "relaciones":
                    out = eng.judge_pair(conn, store, client, model, item, should_stop, num_thread)
                else:
                    out = eng.judge_word(store, client, model, item, should_stop, num_thread)
                if out.status == "stopped":
                    final = "detenido"
                    raise StopIteration
                counters[{"judged": "judged", "rejected": "rejected", "error": "errors", "cached": "cached"}[out.status]] += 1
                if out.tps:
                    tps_values.append(out.tps)
                i += 1
                store.update_job(job_id, done=i, tokens_per_s=(sum(tps_values) / len(tps_values)) if tps_values else None,
                                 **counters)
    except StopIteration:
        pass
    except (AIUnavailable, ModelNotAllowed) as e:
        final, message = "error", str(e)
    except Exception as e:                   # nunca dejar un trabajo "en curso" colgado
        final, message = "error", f"Error inesperado: {e}"
    finally:
        manager.release()                    # siempre se descarga el modelo
    store.update_job(job_id, status=final, message=message, control="",
                     finished_at=now() if final in ("completado", "detenido", "error") else None)
    return final


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--ai-db", required=True)
    ap.add_argument("job_id", type=int)
    a = ap.parse_args(argv)
    conn, store = open_readonly(a.db), AIStore(a.ai_db)
    if not store.acquire_lock(os.getpid()):
        store.update_job(a.job_id, status="error", message="Ya hay otra tarea de IA en curso.")
        return 2
    try:
        s = load_settings(conn)
        client = OllamaClient(s.get("ai_url") or "http://localhost:11434", think_off=s.get("ai_think_off", "1") == "1")
        guard = ResourceGuard(min_free_gb=float(s.get("ai_min_free_gb") or 1.5), start_margin_gb=float(s.get("ai_ram_margin_gb") or 3.0))
        manager = ModelManager(client, models_from(s), guard)
        run_job(a.job_id, conn, store, client, manager, int(s.get("ai_threads") or 6), int(s.get("ai_batch") or 10))
    except Exception as e:
        store.update_job(a.job_id, status="error", message=f"No se pudo iniciar: {e}", finished_at=now())
        return 1
    finally:
        store.release_lock(os.getpid())
    return 0


def start_worker(job_id, db_path, ai_db_path, log_path=None) -> subprocess.Popen:
    """Lanza el trabajador como proceso independiente (no depende de la página abierta)."""
    cmd = [sys.executable, "-m", "ai.worker", "--db", str(db_path), "--ai-db", str(ai_db_path), str(job_id)]
    root = Path(__file__).resolve().parent.parent
    log = open(log_path, "ab") if log_path else subprocess.DEVNULL
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(cmd, cwd=root, stdout=log, stderr=log, creationflags=flags)


if __name__ == "__main__":
    sys.exit(main())
