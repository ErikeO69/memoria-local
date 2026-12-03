"""MEMORIA — Paquetes 1 y 2 (etapas 0 a 6): importación, análisis, cronología y verificación."""
import streamlit as st

import config
from database import db
from interface import ai_center, analysis, dashboard, events, imports, library, verification, vocabulary

st.set_page_config(page_title="MEMORIA", page_icon="🗂️", layout="wide")
config.ensure_dirs()


@st.cache_resource
def get_conn():
    return db.connect(config.DB_PATH)


NEXT = {"Buscador": "etapa 8 (por ahora usa la búsqueda de la Biblioteca)", "Documentos": "etapa 9"}
PAGES = ["Inicio", "Importar archivos", "Biblioteca documental", "Análisis", "Vocabulario", "Centro de IA", "Cronología", "Acontecimientos",
         "Verificación", *NEXT, "Configuración"]

conn = get_conn()
st.sidebar.title("MEMORIA")
page = st.sidebar.radio("Menú", PAGES, label_visibility="collapsed")

if page == "Inicio":
    dashboard.render_home(conn)
elif page == "Importar archivos":
    imports.render(conn)
elif page == "Biblioteca documental":
    library.render(conn)
elif page == "Análisis":
    analysis.render(conn)
elif page == "Vocabulario":
    vocabulary.render(conn)
elif page == "Centro de IA":
    ai_center.render(conn)
elif page == "Cronología":
    events.render_timeline(conn)
elif page == "Acontecimientos":
    events.render_events(conn)
elif page == "Verificación":
    verification.render(conn)
elif page == "Configuración":
    dashboard.render_settings(conn)
else:
    st.title(page)
    st.info(f"Esta sección se construye en la {NEXT[page]}.")
