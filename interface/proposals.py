"""Propuestas de la IA por revisar: relaciones/contradicciones y episodios. Tú aceptas o rechazas."""
import pandas as pd
import streamlit as st

from ai.analysis_engine import accept_episode, resolve_link


def render(conn, store, key="p"):
    st.caption("Cada propuesta trae citas literales de tus mensajes. En una contradicción se muestran las DOS versiones: "
               "la IA no elige cuál es la correcta; al aceptar, ambos quedan como «Contradictorio». Aceptar un episodio "
               "NO confirma sus acontecimientos.")
    desc = lambda i: (conn.execute("SELECT description FROM events WHERE id=?", (i,)).fetchone() or {"description": "(ya no existe)"})["description"]

    st.subheader("Episodios propuestos")
    eps = store.episode_proposals("propuesta")
    if not eps:
        st.info("No hay episodios propuestos. Usa la bandeja de análisis o prepara la tarea «Intérprete».")
    for p in eps:
        with st.container(border=True):
            st.markdown(f"**{p['title']}** · tema: {p['theme']} · {p['model']}")
            st.write(p["summary"])
            if p["period_text"]:
                st.caption(f"Periodo: {p['period_text']}")
            if p["differences"]:
                st.warning(f"Diferencias entre versiones: {p['differences']}")
            for r in p["refs"]:
                st.markdown(f"- Acontecimiento #{r['event_id']} (mensaje #{r['message_id']}): «{r['quote']}»")
            c = st.columns(2)
            if c[0].button("Aceptar episodio", key=f"{key}_epacc_{p['id']}"):
                try:
                    accept_episode(conn, store, p["id"])
                except ValueError as e:
                    st.error(str(e))
                else:
                    st.rerun()
            if c[1].button("Rechazar", key=f"{key}_eprej_{p['id']}"):
                store.set_episode_status(p["id"], "rechazado")
                st.rerun()

    st.subheader("Relaciones y contradicciones propuestas")
    links = store.links("propuesta")
    if not links:
        st.info("No hay relaciones propuestas.")
    for l in links:
        with st.container(border=True):
            st.markdown(f"**{l['relation'].upper()}** · #{l['event_a']} ↔ #{l['event_b']} · {l['model']}")
            st.write(l["reason"])
            c = st.columns(2)
            c[0].markdown(f"**A (#{l['event_a']})**\n\n{desc(l['event_a'])}\n\n> {l['quote_a']}")
            c[1].markdown(f"**B (#{l['event_b']})**\n\n{desc(l['event_b'])}\n\n> {l['quote_b']}")
            b = st.columns(2)
            if b[0].button("Aceptar", key=f"{key}_acc_{l['id']}"):
                resolve_link(conn, store, l["id"], True)
                st.rerun()
            if b[1].button("Rechazar", key=f"{key}_rej_{l['id']}"):
                resolve_link(conn, store, l["id"], False)
                st.rerun()

    bad = store.conn.execute("SELECT kind, subject_key, model, reason, created_at FROM ai_judgments WHERE valid=0 "
                             "ORDER BY id DESC LIMIT 15").fetchall()
    if bad:
        st.markdown("**Por qué se descartó lo último**")
        st.dataframe(pd.DataFrame([dict(r) for r in bad]).rename(columns={"kind": "tipo", "subject_key": "elemento",
                     "model": "modelo", "reason": "motivo", "created_at": "cuándo"}), hide_index=True, use_container_width=True)
        st.caption("cita_no_verificada / citas_insuficientes = el modelo citó algo que no está literal en tus mensajes · "
                   "esquema_invalido = respuesta mal formada · truncado = se acabó el límite antes de responder · "
                   "json_invalido = no devolvió JSON")
    stats = store.conn.execute("SELECT kind, COUNT(*) n, SUM(valid) ok FROM ai_judgments GROUP BY kind").fetchall()
    if stats:
        st.caption("Opiniones guardadas: " + " · ".join(
            f"{r['kind']}: {r['ok']} válidas de {r['n']} ({100 * (r['n'] - r['ok']) // r['n']}% descartadas)" for r in stats))
