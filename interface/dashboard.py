"""Pantallas Inicio y Configuración."""
import pandas as pd
import streamlit as st

import config
from core.extractor import get_tz
from database import db
from interface.ai_center import get_store


def render_home(conn):
    st.title("MEMORIA")
    st.caption("Todo se procesa en tu equipo. Nada se envía a internet.")
    s = db.stats(conn)
    c = st.columns(4)
    c[0].metric("Archivos importados", s["archivos"])
    c[1].metric("Conversaciones", s["conversaciones"])
    c[2].metric("Mensajes", s["mensajes"])
    c[3].metric("Mensajes tuyos", s["mensajes_usuario"])
    rows = conn.execute("SELECT s.origin AS origen, COUNT(m.id) AS mensajes FROM sources s "
                        "LEFT JOIN messages m ON m.source_id=s.id WHERE s.status='ok' AND s.origin IS NOT NULL "
                        "GROUP BY s.origin ORDER BY 2 DESC").fetchall()
    if rows:
        st.subheader("Mensajes por origen")
        st.dataframe(pd.DataFrame([dict(r) for r in rows]), hide_index=True, use_container_width=True)
    else:
        st.info("Aún no hay datos. Ve a **Importar archivos** para empezar.")


def render_settings(conn):
    st.title("Configuración")
    st.subheader("Tu identidad en las fuentes")
    st.caption("Sirve para saber qué mensajes son tuyos. En WhatsApp tus mensajes aparecen con el nombre "
               "con que tu propio contacto está guardado.")
    names = st.text_area("Mi nombre en WhatsApp (uno por línea o separados por coma)",
                         db.get_setting(conn, "own_names"))
    emails = st.text_area("Mis correos (notas enviadas a ti mismo)", db.get_setting(conn, "own_emails"))
    tz = st.text_input("Zona horaria de los chats de WhatsApp",
                       db.get_setting(conn, "timezone", config.DEFAULT_TIMEZONE))
    if st.button("Guardar configuración"):
        _, warn = get_tz(tz)
        if warn:
            st.error(warn)
        else:
            db.set_setting(conn, "own_names", names)
            db.set_setting(conn, "own_emails", emails)
            db.set_setting(conn, "timezone", tz)
            st.success("Configuración guardada.")
    st.divider()
    st.subheader("Respaldo de la base de datos")
    st.caption(f"Base actual: {config.DB_PATH}")
    if st.button("Crear respaldo ahora"):
        st.success(f"Respaldo creado: {db.backup(conn, config.EXPORTS_DIR)}")
        st.success(f"Respaldo de las opiniones de IA: {get_store().backup(config.EXPORTS_DIR)}")
    st.caption("Los respaldos aún no van cifrados; el cifrado se deja preparado para una etapa posterior.")
