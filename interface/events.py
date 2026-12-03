"""Pantallas Cronología y Acontecimientos."""
import pandas as pd
import streamlit as st

from core import classifier, timeline
from core.timeline import STATUS_LABELS
from interface import verification
from interface.ai_center import get_store

LABEL_TO_STATUS = {v: k for k, v in STATUS_LABELS.items()}


def _filters(conn, key):
    labels = classifier.category_labels(conn)
    inv = {v: k for k, v in labels.items()}
    c = st.columns(3)
    cats = c[0].multiselect("Categoría", list(labels.values()), key=f"{key}_cat")
    default = [s for s in STATUS_LABELS.values() if s != "Descartado"]
    sts = c[1].multiselect("Estado", list(STATUS_LABELS.values()), default=default, key=f"{key}_st")
    minc = c[2].slider("Confianza mínima", 0.0, 1.0, 0.0, 0.05, key=f"{key}_conf")
    return [LABEL_TO_STATUS[s] for s in sts] or None, [inv[x] for x in cats] or None, minc


def render_timeline(conn):
    st.title("Cronología")
    st.caption("«Hecho» = fecha que dice el texto. «Mención» = solo sabemos cuándo lo escribiste. «Sin fecha» = sin ninguna. "
               "Si hay fechas distintas, se muestran todas. Nunca se inventa una fecha.")
    sts, cats, minc = _filters(conn, "tl")
    only = st.checkbox("Solo con fecha del hecho", key="tl_only")
    rows = timeline.build_timeline(conn, sts, cats, minc, only_dated=only, ai_hints_fn=get_store().event_hints)
    if not rows:
        st.info("Aún no hay acontecimientos. Ejecuta el análisis en la sección Análisis.")
        return
    df = pd.DataFrame(rows)[["desde", "hasta", "fecha_tipo", "precision", "categoria", "descripcion", "estado",
                             "confianza", "en_conflicto", "ia", "fechas", "id"]]
    st.dataframe(df, hide_index=True, use_container_width=True)
    st.download_button("Descargar CSV", df.to_csv(index=False).encode("utf-8-sig"), "cronologia.csv", "text/csv")


def render_events(conn):
    st.title("Acontecimientos")
    sts, cats, minc = _filters(conn, "ev")
    rows = timeline.build_timeline(conn, sts, cats, minc, order="confianza", ai_hints_fn=get_store().event_hints)
    st.caption(f"{len(rows)} acontecimiento(s). Para revisarlos usa la sección Verificación.")
    if rows:
        st.dataframe(pd.DataFrame(rows)[["id", "confianza", "categoria", "descripcion", "estado", "ia", "fecha_tipo", "desde", "fechas"]],
                     hide_index=True, use_container_width=True)
        eid = st.selectbox("Ver detalle", [r["id"] for r in rows], format_func=lambda i: f"#{i}")
        verification.render_detail(conn, eid, editable=False)
