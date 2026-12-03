"""Historial: cronología, acontecimientos y verificación en UN solo módulo, con la IA integrada."""
import json

import pandas as pd
import streamlit as st

from ai import jobs
from ai.worker import models_from
from core import classifier, timeline, verifier
from core.timeline import STATUS_LABELS
from database import db
from interface import ai_center, proposals, verification

LABEL_TO_STATUS = {v: k for k, v in STATUS_LABELS.items()}
BAD_TYPES = ("pregunta", "hipotetico", "cita_ajena", "consejo_ia")


def _tray(conn) -> list:
    try:
        return [int(i) for i in json.loads(db.get_setting(conn, "bandeja", "[]"))]
    except ValueError:
        return []


def _set_tray(conn, ids) -> None:
    db.set_setting(conn, "bandeja", json.dumps(sorted({int(i) for i in ids})))


def _models(conn) -> dict:
    return models_from(ai_center._settings(conn))


def render(conn):
    store = ai_center.get_store()
    st.title("Historial")
    st.caption("Todo en un lugar: filtra, marca, manda a analizar con la IA y revisa lo que estudió. "
               "La IA propone; tú decides.")
    ai_center._panel(store)
    t1, t2, t3, t4, t5 = st.tabs(["Acontecimientos", "Bandeja de análisis", "Propuestas de la IA", "Episodios", "Mi historial"])
    with t1:
        _tab_events(conn, store)
    with t2:
        _tab_tray(conn, store)
    with t3:
        proposals.render(conn, store, "hist")
    with t4:
        _tab_episodes(conn)
    with t5:
        _tab_story(conn, store)


# ------------------------------------------------------------------ 1) acontecimientos
def _tab_events(conn, store):
    labels = classifier.category_labels(conn)
    inv = {v: k for k, v in labels.items()}
    c = st.columns(4)
    cats = c[0].multiselect("Categoría", list(labels.values()), key="h_cat")
    default = [s for s in STATUS_LABELS.values() if s != "Descartado"]
    sts = c[1].multiselect("Estado", list(STATUS_LABELS.values()), default=default, key="h_st")
    minc = c[2].slider("Confianza mínima", 0.0, 1.0, 0.0, 0.05, key="h_conf")
    text = c[3].text_input("Contiene texto", key="h_txt")
    c = st.columns(4)
    only_dated = c[0].checkbox("Solo con fecha del hecho", key="h_dated")
    only_ai = c[1].checkbox("Solo los que la IA ya estudió", key="h_ai")
    hide_bad = c[2].checkbox("Ocultar pregunta, hipótesis o texto ajeno (según la IA)", key="h_hide")
    order = "confianza" if c[3].radio("Orden", ["Fecha", "Confianza"], horizontal=True, key="h_ord") == "Confianza" else "fecha"
    rows = timeline.build_timeline(conn, [LABEL_TO_STATUS[x] for x in sts] or None, [inv[x] for x in cats] or None,
                                   minc, text or None, only_dated, order, ai_hints_fn=store.event_hints)
    if only_ai:
        rows = [r for r in rows if r["ia_tipo"]]
    if hide_bad:
        rows = [r for r in rows if r["ia_tipo"] not in BAD_TYPES]
    tray = set(_tray(conn))
    st.caption(f"{len(rows)} acontecimiento(s) · {len(tray)} en la bandeja. «ia» = lo que la IA sugiere (no vinculante).")
    if not rows:
        return st.info("Aún no hay acontecimientos. Importa archivos y ejecuta el Análisis.")
    df = pd.DataFrame(rows)[["id", "fecha_tipo", "desde", "categoria", "descripcion", "estado", "confianza", "ia", "versiones", "en_conflicto"]]
    df.insert(0, "sel", False)
    df.insert(1, "bandeja", [r["id"] in tray for r in rows])
    edited = st.data_editor(df, hide_index=True, use_container_width=True, key="h_table",
                            disabled=[x for x in df.columns if x != "sel"])
    ids = edited.loc[edited["sel"], "id"].tolist()
    st.write(f"Seleccionados: {len(ids)}")
    if st.button(f"📥 Enviar {len(ids)} a la bandeja de análisis", disabled=not ids, key="h_to_tray"):
        _set_tray(conn, tray | set(ids))
        st.rerun()
    _bulk_status(conn, ids, "h")
    st.divider()
    eid = st.selectbox("Revisar uno (con sus mensajes originales)", [r["id"] for r in rows], key="h_pick",
                       format_func=lambda i: f"#{i} · " + next(r["descripcion"][:90] for r in rows if r["id"] == i))
    verification.render_detail(conn, eid, editable=True)


def _bulk_status(conn, ids, key):
    """Cambio de estado en lote CON vista previa: nada se aplica sin tu segundo clic."""
    b = st.columns(4)
    for col, (label, status) in zip(b, [("Declarado", "declarado"), ("Confirmado", "confirmado"),
                                         ("Hipótesis", "hipotesis"), ("Descartado", "descartado")]):
        if col.button(f"Marcar {label}", disabled=not ids, key=f"{key}_bulk_{status}"):
            st.session_state[f"{key}_pending"] = (list(ids), status)
    pending = st.session_state.get(f"{key}_pending")
    if pending:
        pids, status = pending
        st.warning(f"Vas a marcar {len(pids)} acontecimiento(s) como **{STATUS_LABELS[status]}**:")
        for i in pids[:10]:
            row = conn.execute("SELECT description FROM events WHERE id=?", (i,)).fetchone()
            st.caption(f"#{i} · {row['description'][:120] if row else ''}")
        if len(pids) > 10:
            st.caption(f"… y {len(pids) - 10} más")
        c = st.columns(2)
        if c[0].button(f"Sí, aplicar a {len(pids)}", key=f"{key}_pending_ok", type="primary"):
            verifier.bulk_set_status(conn, pids, status)
            del st.session_state[f"{key}_pending"]
            st.rerun()
        if c[1].button("Cancelar", key=f"{key}_pending_no"):
            del st.session_state[f"{key}_pending"]
            st.rerun()


# ------------------------------------------------------------------------- 2) bandeja
def _tab_tray(conn, store):
    tray = _tray(conn)
    st.caption("Aquí quedan los acontecimientos que marcaste para analizar. Elige qué IA los estudia; cuando termine, "
               "sus resultados aparecen en esta misma tabla.")
    if not tray:
        return st.info("La bandeja está vacía. En «Acontecimientos» marca varios y pulsa «Enviar a la bandeja».")
    hints = store.event_hints(tray)
    rows = [r for r in timeline.build_timeline(conn, None, None, 0.0, ai_hints_fn=store.event_hints) if r["id"] in set(tray)]
    df = pd.DataFrame([{"id": r["id"], "descripcion": r["descripcion"][:110], "estado": r["estado"], "confianza": r["confianza"],
                        "estudiado": "✅" if r["id"] in hints else "—", "tipo (IA)": (hints.get(r["id"]) or {}).get("tipo", ""),
                        "resumen (IA)": (hints.get(r["id"]) or {}).get("resumen", ""), "sugiere": (hints.get(r["id"]) or {}).get("sugerencia", ""),
                        "modelo": (hints.get(r["id"]) or {}).get("modelo", "")} for r in rows])
    df.insert(0, "sel", False)
    edited = st.data_editor(df, hide_index=True, use_container_width=True, key="t_table",
                            disabled=[x for x in df.columns if x != "sel"])
    sel = edited.loc[edited["sel"], "id"].tolist()
    target = sel or tray
    st.caption(f"Las acciones se aplican a {'los ' + str(len(sel)) + ' seleccionados' if sel else 'toda la bandeja (' + str(len(tray)) + ')'}.")
    c = st.columns(3)
    if c[0].button("Quitar seleccionados", disabled=not sel, key="t_rm"):
        _set_tray(conn, set(tray) - set(sel))
        st.rerun()
    if c[1].button("Vaciar bandeja", key="t_clear"):
        _set_tray(conn, [])
        st.rerun()
    if c[2].button("🔄 Actualizar resultados", key="t_refresh"):
        st.rerun()

    s = ai_center._settings(conn)
    models = _models(conn)
    cap = int(s.get("ai_cap_rapido") or 20)
    st.subheader("Pedir a la IA")
    a = st.columns(3)
    if a[0].button("Analizar con Qwen", key="t_qwen"):
        plan = jobs.plan_event_job_from_ids(store, models["rapido"], target, cap)
        jid = jobs.create_from_plan(store, models, plan)
        st.success(f"Tarea #{jid} preparada: {len(plan['items'])} fragmentos, {jobs.fmt_eta(plan['est'])}. Inícila abajo.")
    if a[1].button("Agrupar en episodio (intérprete)", key="t_interp", disabled=not 2 <= len(target) <= 5):
        plan = jobs.plan_manual_group_job(store, target)
        jid = jobs.create_from_plan(store, models, plan)
        st.success(f"Tarea #{jid} preparada ({jobs.fmt_eta(plan['est'])}). Inícila abajo.")
    if a[2].button("Comparar con DeepSeek", key="t_deep", disabled=not 2 <= len(target) <= 4):
        plan = jobs.plan_pair_job_from_ids(conn, store, target)
        jid = jobs.create_from_plan(store, models, plan)
        st.warning(f"Tarea #{jid} preparada: {len(plan['items'])} pares, {jobs.fmt_eta(plan['est'])} (DeepSeek es lento).")
    st.caption("Agrupar: de 2 a 5 acontecimientos. Comparar: de 2 a 4. Si no marcas nada, se usa toda la bandeja.")
    ai_center.start_box(store, "hist")
    with st.expander("Agrupar a mano (sin IA)"):
        title = st.text_input("Título del episodio", key="t_title")
        summary = st.text_area("Resumen con tus palabras", key="t_summary")
        if st.button("Crear episodio", key="t_manual", disabled=len(target) < 2):
            try:
                verifier.create_episode(conn, title, summary, target)
                st.success("Episodio creado.")
            except ValueError as e:
                st.error(str(e))


# ----------------------------------------------------------------------- 4) episodios
def _tab_episodes(conn):
    eps = conn.execute("SELECT * FROM episodes ORDER BY id DESC").fetchall()
    if not eps:
        return st.info("Todavía no hay episodios. Acepta una propuesta de la IA o crea uno a mano desde la bandeja.")
    for ep in eps:
        with st.expander(f"#{ep['id']} · {ep['title']} · {ep['theme'] or ''}"):
            title = st.text_input("Título", ep["title"], key=f"e_t_{ep['id']}")
            summary = st.text_area("Resumen", ep["summary"], key=f"e_s_{ep['id']}")
            period = st.text_input("Periodo", ep["period_text"] or "", key=f"e_p_{ep['id']}")
            notes = st.text_area("Notas", ep["notes"] or "", key=f"e_n_{ep['id']}")
            if ep["differences"]:
                st.warning(f"Diferencias entre versiones: {ep['differences']}")
            for m in conn.execute("SELECT em.event_id, em.quote, e.description, e.status FROM episode_members em "
                                  "JOIN events e ON e.id=em.event_id WHERE em.episode_id=?", (ep["id"],)):
                c = st.columns([8, 1])
                c[0].markdown(f"- #{m['event_id']} ({STATUS_LABELS[m['status']]}): {m['description'][:140]}" +
                              (f"  \n  > «{m['quote']}»" if m["quote"] else ""))
                if c[1].button("Quitar", key=f"e_rm_{ep['id']}_{m['event_id']}"):
                    verifier.remove_episode_member(conn, ep["id"], m["event_id"])
                    st.rerun()
            b = st.columns(2)
            if b[0].button("Guardar cambios", key=f"e_save_{ep['id']}"):
                verifier.update_episode(conn, ep["id"], title, summary, notes, period)
                st.rerun()
            if b[1].button("Eliminar episodio", key=f"e_del_{ep['id']}"):
                verifier.delete_episode(conn, ep["id"])
                st.rerun()


# --------------------------------------------------------------------- 5) mi historial
def _tab_story(conn, store):
    st.caption("Tu historia con lo que declaraste o confirmaste, en orden. Solo entra lo que ya revisaste tú.")
    labels = classifier.category_labels(conn)
    inv = {v: k for k, v in labels.items()}
    default = [labels[k] for k in ("consumo", "recuperacion") if k in labels]
    cats = st.multiselect("Temas", list(labels.values()), default=default, key="s_cats")
    rows = timeline.build_timeline(conn, ["declarado", "confirmado"], [inv[c] for c in cats] or None, 0.0, order="fecha")
    eps = conn.execute("SELECT * FROM episodes ORDER BY id").fetchall()
    if not rows and not eps:
        return st.info("Aún no hay nada declarado o confirmado. Revisa acontecimientos en la pestaña «Acontecimientos».")
    if eps:
        st.subheader("Episodios")
        for ep in eps:
            st.markdown(f"**{ep['title']}** ({ep['period_text'] or 'periodo no indicado'}) — {ep['summary']}")
    st.subheader("Línea de tiempo")
    lines = []
    for r in rows:
        when = {"hecho": r["desde"], "mención": f"mencionado el {r['desde']}", "sin fecha": "sin fecha"}[r["fecha_tipo"]]
        lines.append(f"- [{when}] {r['categoria']}: {r['descripcion']} ({r['estado']})")
        st.markdown(lines[-1])
    txt = "MI HISTORIAL\n\n" + "\n".join(f"{ep['title']} ({ep['period_text'] or 'periodo no indicado'}): {ep['summary']}" for ep in eps) \
        + "\n\n" + "\n".join(lines)
    c = st.columns(2)
    c[0].download_button("Descargar TXT", txt.encode("utf-8"), "mi_historial.txt", "text/plain")
    if rows:
        c[1].download_button("Descargar CSV", pd.DataFrame(rows)[["desde", "hasta", "fecha_tipo", "categoria", "descripcion", "estado", "fechas"]]
                             .to_csv(index=False).encode("utf-8-sig"), "mi_historial.csv", "text/csv")
