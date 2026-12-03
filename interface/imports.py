"""Pantalla Importar archivos."""
import pandas as pd
import streamlit as st

import config
from core.importer import Importer
from database import db

ICON = {"importado": "✅", "duplicado": "♻️", "error": "❌", "omitido": "⏭️", "contenedor": "📦"}


def _importer(conn):
    return Importer(conn, db.split_list(db.get_setting(conn, "own_names")),
                    db.split_list(db.get_setting(conn, "own_emails")),
                    db.get_setting(conn, "timezone", config.DEFAULT_TIMEZONE))


def render(conn):
    st.title("Importar archivos")
    if not db.get_setting(conn, "own_names"):
        st.warning("Antes de importar WhatsApp, indica tu nombre en **Configuración** para reconocer tus mensajes.")
    st.caption("Formatos de este paquete: JSON (ChatGPT, Claude), TXT/ZIP de WhatsApp, TXT/MD, EML y MBOX. "
               "Los archivos ya importados se detectan por su huella SHA-256 y se omiten.")
    files = st.file_uploader("Selecciona archivos", accept_multiple_files=True,
                             type=["json", "txt", "md", "zip", "eml", "mbox"])
    folder = st.text_input("…o escribe la ruta de una carpeta (recomendado para archivos muy grandes)")
    if st.button("Importar", type="primary"):
        imp, reports = _importer(conn), []
        with st.spinner("Procesando…"):
            for f in files or []:
                reports += imp.import_file(f.name, f.getvalue())
            if folder.strip():
                reports += imp.import_path(folder.strip())
        if not reports:
            st.info("No seleccionaste nada.")
            return
        table = [{"": ICON.get(r.status, ""), "Archivo": r.name, "Estado": r.status, "Origen": r.origin or "",
                  "Conversaciones": r.conversations, "Mensajes nuevos": r.messages,
                  "Duplicados": r.duplicates, "Ramas alternas": r.off_branch,
                  "Omitidos": ", ".join(f"{k}: {v}" for k, v in r.omitted.items()),
                  "Detalle": r.detail} for r in reports]
        st.dataframe(pd.DataFrame(table), hide_index=True, use_container_width=True)
        for r in reports:
            for w in r.warnings:
                st.warning(f"{r.name}: {w}")
