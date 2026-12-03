"""Centro de IA: estado, tareas con vista previa, pausa/parada y propuestas por revisar."""
import time

import pandas as pd
import streamlit as st

import config
from ai import jobs
from ai.analysis_engine import resolve_link
from ai.ollama_client import AIUnavailable, OllamaClient
from ai.resources import snapshot
from ai.store import AIStore
from ai.worker import DEFAULT_MODELS, models_from, start_worker
from database import db

STATUS_ICON = {"lista": "🕒", "en_curso": "⏳", "pausado": "⏸️", "detenido": "⏹️", "completado": "✅", "error": "❌"}
KIND_LABEL = {"eventos": "Juzgar acontecimientos (Qwen)", "relaciones": "Comparar casos complejos (DeepSeek)",
              "vocabulario": "Opinar sobre vocabulario (Qwen)"}


@st.cache_resource
def get_store():
    return AIStore(config.AI_DB_PATH)


def _settings(conn) -> dict:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}


def _client(conn) -> OllamaClient:
    s = _settings(conn)
    return OllamaClient(s.get("ai_url") or "http://localhost:11434", think_off=s.get("ai_think_off", "1") == "1")


def _eta(job) -> str:
    remaining = max(job["total"] - job["done"], 0)
    per = (job["est_seconds"] or 0) / max(job["total"], 1)
    return jobs.fmt_eta(remaining * per) if remaining else "—"


def _job_panel(store):
    job = store.active_job()
    if not job:
        return st.caption("No hay ninguna tarea de IA en curso.")
    st.markdown(f"**{STATUS_ICON['en_curso']} #{job['id']} · {KIND_LABEL.get(job['kind'], job['kind'])}** · {job['model']}")
    st.progress(job["done"] / max(job["total"], 1), text=f"{job['done']} de {job['total']} · quedan {_eta(job)}")
    st.caption(f"Válidos {job['judged']} · descartados por verificación {job['rejected']} · errores {job['errors']} · "
               f"en caché {job['cached']}" + (f" · {job['tokens_per_s']:.1f} tokens/s" if job["tokens_per_s"] else ""))
    c = st.columns(2)
    if c[0].button("⏸ Pausar (libera la RAM)", key=f"pause_{job['id']}"):
        store.update_job(job["id"], control="pausar")
    if c[1].button("⏹ Detener ya", key=f"stop_{job['id']}"):
        store.update_job(job["id"], control="detener")
    s = snapshot()
    st.caption(f"RAM libre {s['ram_free_gb']} de {s['ram_total_gb']} GB" +
               (f" · CPU de otras apps {s['cpu_other_pct']}%" if s["cpu_other_pct"] is not None else ""))


_panel = st.fragment(run_every=2)(_job_panel) if hasattr(st, "fragment") else _job_panel


def render(conn):
    store = get_store()
    store.prune({r["id"] for r in conn.execute("SELECT id FROM events")})
    st.title("Centro de IA")
    st.caption("La IA propone; tú decides. Todo corre en tu PC, un modelo y una tarea a la vez, y nada arranca solo. "
               "Sus opiniones se guardan aparte (ai.db) y no pueden modificar tus hechos.")
    tab_state, tab_tasks, tab_props = st.tabs(["Estado y ajustes", "Tareas", "Propuestas por revisar"])
    with tab_state:
        _render_state(conn)
    with tab_tasks:
        _render_tasks(conn, store)
    with tab_props:
        _render_proposals(conn, store)


def _render_state(conn):
    s = _settings(conn)
    c = st.columns(2)
    url = c[0].text_input("Dirección de Ollama (solo local)", s.get("ai_url") or "http://localhost:11434")
    threads = c[1].number_input("Hilos de CPU para la IA", 1, 24, int(s.get("ai_threads") or 6))
    c = st.columns(2)
    m_fast = c[0].text_input("Modelo rápido (clasificar, extraer, vocabulario)", s.get("ai_model_rapido") or DEFAULT_MODELS["rapido"])
    m_reason = c[1].text_input("Modelo de razonamiento (contradicciones)", s.get("ai_model_razonamiento") or DEFAULT_MODELS["razonamiento"])
    c = st.columns(4)
    batch = c[0].number_input("Lote (10 a 20)", 10, 20, int(s.get("ai_batch") or 10))
    cap_f = c[1].number_input("Tope Qwen por tarea", 5, 200, int(s.get("ai_cap_rapido") or 20))
    cap_r = c[2].number_input("Tope DeepSeek por tarea", 1, 30, int(s.get("ai_cap_razonamiento") or 5))
    margin = c[3].number_input("Margen de RAM (GB)", 1.0, 8.0, float(s.get("ai_ram_margin_gb") or 3.0), 0.5)
    think_off = st.checkbox("Desactivar el «razonamiento interno» cuando el modelo lo permita (más rápido)",
                            s.get("ai_think_off", "1") == "1")
    if st.button("Guardar ajustes de IA"):
        if "coder" in (m_fast + m_reason).lower():
            st.error("El modelo de programación no puede usarse en el flujo autobiográfico.")
        else:
            for k, v in {"ai_url": url, "ai_threads": threads, "ai_model_rapido": m_fast, "ai_model_razonamiento": m_reason,
                         "ai_batch": batch, "ai_cap_rapido": cap_f, "ai_cap_razonamiento": cap_r,
                         "ai_ram_margin_gb": margin, "ai_think_off": int(think_off)}.items():
                db.set_setting(conn, k, str(v))
            st.success("Ajustes guardados.")
    if st.button("Probar conexión con Ollama"):
        try:
            client = _client(conn)
            installed = {m["name"]: m["size"] for m in client.list_models()}
            st.success(f"Ollama responde. Modelos instalados: {', '.join(installed) or 'ninguno'}")
            for role, name in models_from(_settings(conn)).items():
                st.write(("✅ " if name in installed else "❌ no instalado: ") + f"{role}: {name}")
            st.write("En memoria ahora: " + (", ".join(m["name"] for m in client.running()) or "ninguno"))
        except AIUnavailable as e:
            st.error(str(e))
    sn = snapshot()
    st.caption(f"RAM libre {sn['ram_free_gb']} de {sn['ram_total_gb']} GB.")
    st.info("Para que Ollama mismo respete «un modelo y una tarea a la vez», define estas variables de entorno en "
            "Windows y reinicia Ollama:  OLLAMA_MAX_LOADED_MODELS=1  y  OLLAMA_NUM_PARALLEL=1")


def _render_tasks(conn, store):
    _panel(store)
    s = _settings(conn)
    models = models_from(s)
    st.subheader("Preparar una tarea")
    c = st.columns(2)
    with c[0]:
        st.markdown("**Juzgar acontecimientos (Qwen)**")
        n = st.number_input("Cuántos (los de mayor confianza primero)", 1, 200, int(s.get("ai_cap_rapido") or 20), key="n_ev")
        if st.button("Preparar vista previa", key="prep_ev"):
            plan = jobs.plan_event_job(conn, store, models["rapido"], int(n))
            if plan["items"]:
                jid = jobs.create_from_plan(store, models, plan)
                st.success(f"Tarea #{jid} preparada: {len(plan['items'])} fragmentos, {jobs.fmt_eta(plan['est'])}.")
            else:
                st.info("No hay acontecimientos pendientes sin juzgar.")
    with c[1]:
        st.markdown("**Comparar casos complejos (DeepSeek)**")
        cap = st.number_input("Máximo de pares", 1, 30, int(s.get("ai_cap_razonamiento") or 5), key="n_rel")
        if st.button("Buscar casos y preparar", key="prep_rel"):
            plan = jobs.plan_relation_job(conn, store, None, int(cap))
            if plan["items"]:
                for p in plan["items"]:
                    st.write(f"- #{p['a']} ↔ #{p['b']}: {p['motivo']}")
                jid = jobs.create_from_plan(store, models, plan)
                st.warning(f"Tarea #{jid} preparada: {len(plan['items'])} pares, {jobs.fmt_eta(plan['est'])} "
                           "(DeepSeek piensa antes de responder: es lento). Conviene correr primero la de Qwen.")
            else:
                st.info("No encontré pares con el mismo tema que comparar.")
    st.subheader("Iniciar o reanudar")
    ready = [j for j in store.jobs(30) if j["status"] in ("lista", "pausado")]
    if ready:
        pick = st.selectbox("Tarea", ready, format_func=lambda j: f"#{j['id']} · {KIND_LABEL.get(j['kind'])} · "
                            f"{j['done']}/{j['total']} · {STATUS_ICON[j['status']]} {j['status']} · {jobs.fmt_eta(j['est_seconds'] or 0)}")
        if pick["message"]:
            st.caption(f"Último aviso: {pick['message']}")
        ok = st.checkbox("Entiendo que usará CPU y RAM de mi equipo mientras dura", key="ok_start")
        if st.button("▶ Iniciar / reanudar", disabled=not ok, type="primary"):
            if store.active_job():
                st.error("Ya hay una tarea de IA en curso. Espera, páusala o deténla.")
            else:
                start_worker(pick["id"], config.DB_PATH, config.AI_DB_PATH, config.AI_LOG_PATH)
                time.sleep(1)
                st.rerun()
    else:
        st.caption("No hay tareas preparadas.")
    st.subheader("Historial")
    hist = store.jobs(10)
    if hist:
        st.dataframe(pd.DataFrame([{"id": j["id"], "tarea": KIND_LABEL.get(j["kind"]), "estado": j["status"],
                                    "hechos": f"{j['done']}/{j['total']}", "válidos": j["judged"], "descartados": j["rejected"],
                                    "errores": j["errors"], "aviso": j["message"]} for j in hist]),
                     hide_index=True, use_container_width=True)


def _render_proposals(conn, store):
    st.caption("Cada propuesta trae las citas literales de tus mensajes. Si hay contradicción, se muestran las DOS "
               "versiones: la IA no elige cuál es la correcta; al aceptar, ambos quedan como «Contradictorio».")
    links = store.links("propuesta")
    if not links:
        st.info("No hay propuestas pendientes.")
    for l in links:
        ea = conn.execute("SELECT description FROM events WHERE id=?", (l["event_a"],)).fetchone()
        eb = conn.execute("SELECT description FROM events WHERE id=?", (l["event_b"],)).fetchone()
        with st.container(border=True):
            st.markdown(f"**{l['relation'].upper()}** · #{l['event_a']} ↔ #{l['event_b']} · {l['model']}")
            st.write(l["reason"])
            c = st.columns(2)
            c[0].markdown(f"**A (#{l['event_a']})**\n\n{ea['description'] if ea else ''}\n\n> {l['quote_a']}")
            c[1].markdown(f"**B (#{l['event_b']})**\n\n{eb['description'] if eb else ''}\n\n> {l['quote_b']}")
            b = st.columns(2)
            if b[0].button("Aceptar", key=f"acc_{l['id']}"):
                resolve_link(conn, store, l["id"], True)
                st.rerun()
            if b[1].button("Rechazar", key=f"rej_{l['id']}"):
                resolve_link(conn, store, l["id"], False)
                st.rerun()
    stats = store.conn.execute("SELECT kind, COUNT(*) n, SUM(valid) ok FROM ai_judgments GROUP BY kind").fetchall()
    if stats:
        st.caption("Opiniones guardadas: " + " · ".join(
            f"{r['kind']}: {r['ok']} válidas de {r['n']} ({100 * (r['n'] - r['ok']) // r['n']}% descartadas)" for r in stats))
