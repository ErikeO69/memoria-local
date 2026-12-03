"""Pantalla Análisis: palabras clave editables y ejecución del análisis determinista."""
import pandas as pd
import streamlit as st

import config
from core import classifier
from core.analyzer import run_analysis
from core.normalizer import fold
from database import db


def render(conn):
    classifier.ensure_seed(conn)
    st.title("Análisis")
    labels = classifier.category_labels(conn)
    by_label = {v: k for k, v in labels.items()}

    st.subheader("Palabras clave por categoría")
    st.caption("Edita, agrega o desactiva términos. Ignora acentos y mayúsculas; termina un término en * para "
               "aceptar variantes (ej. consum*). El peso (0.1 a 1) indica qué tan específico es: pon pesos bajos "
               "a palabras ambiguas. Las categorías de origen «base» vienen desactivadas.")
    rows = conn.execute(
        "SELECT c.label AS categoria, k.term AS termino, k.weight AS peso, k.active AS activo, k.source AS origen "
        "FROM keywords k JOIN categories c ON c.key=k.category_key ORDER BY c.position, k.term").fetchall()
    df = pd.DataFrame([dict(r) for r in rows], columns=["categoria", "termino", "peso", "activo", "origen"])
    df["activo"] = df["activo"].astype(bool)
    edited = st.data_editor(
        df, num_rows="dynamic", hide_index=True, use_container_width=True, key="kw_editor",
        column_config={
            "categoria": st.column_config.SelectboxColumn("Categoría", options=list(labels.values()), required=True),
            "termino": st.column_config.TextColumn("Término o frase", required=True),
            "peso": st.column_config.NumberColumn("Peso", min_value=0.1, max_value=1.0, step=0.05, default=0.6),
            "activo": st.column_config.CheckboxColumn("Activo", default=True),
            "origen": st.column_config.TextColumn("Origen", disabled=True)})
    if st.button("Guardar palabras clave"):
        conn.execute("DELETE FROM keywords")
        saved = 0
        for _, r in edited.iterrows():
            term = str(r["termino"] or "").strip()
            cat = by_label.get(r["categoria"])
            if not term or not cat:
                continue
            weight = float(r["peso"]) if pd.notna(r["peso"]) else 0.6
            active = int(bool(r["activo"])) if pd.notna(r["activo"]) else 1
            src = r["origen"] if isinstance(r["origen"], str) and r["origen"] else "usuario"
            saved += conn.execute("INSERT OR IGNORE INTO keywords(category_key,term,term_norm,weight,active,source) "
                                  "VALUES(?,?,?,?,?,?)", (cat, term, fold(term).strip(), weight, active, src)).rowcount
        conn.commit()
        st.success(f"{saved} términos guardados.")

    st.divider()
    st.subheader("Ejecutar análisis")
    st.caption("Solo lee tus mensajes (nunca los de la IA ni los de otras personas). Cada hallazgo queda como "
               "«Pendiente» hasta que lo revises. Puedes ejecutarlo las veces que quieras: no duplica ni toca "
               "lo que ya revisaste.")
    include = st.checkbox("Incluir mensajes muy largos (probable texto pegado)", value=False)
    if st.button("Ejecutar análisis", type="primary"):
        with st.spinner("Analizando…"):
            s = run_analysis(conn, db.get_setting(conn, "timezone", config.DEFAULT_TIMEZONE), include)
        c = st.columns(4)
        c[0].metric("Mensajes revisados", s.scanned)
        c[1].metric("Con coincidencias", s.with_hits)
        c[2].metric("Acontecimientos nuevos", s.events_new)
        c[3].metric("Actualizados", s.events_updated)
        st.caption(f"Fechas detectadas: {s.dates} · Protegidos (ya revisados): {s.events_protected} · "
                   f"Pendientes retirados por palabras desactivadas: {s.events_removed}")
