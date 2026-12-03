"""Pantalla Biblioteca documental: archivos, mensajes, búsqueda y borrado."""
import pandas as pd
import streamlit as st

from core.importer import delete_source


def _fts_query(q: str) -> str:
    return " ".join('"' + t.replace('"', "") + '"' for t in q.split())


def render(conn):
    st.title("Biblioteca documental")
    tab_files, tab_msgs = st.tabs(["Archivos", "Mensajes y búsqueda"])
    with tab_files:
        rows = conn.execute(
            "SELECT s.id, s.original_name AS archivo, s.origin AS origen, s.fmt AS formato, s.status AS estado, "
            "s.imported_at AS importado, (SELECT COUNT(*) FROM messages m WHERE m.source_id=s.id) AS mensajes, "
            "s.error FROM sources s ORDER BY s.id DESC").fetchall()
        if not rows:
            st.info("Todavía no hay archivos.")
        else:
            st.dataframe(pd.DataFrame([dict(r) for r in rows]), hide_index=True, use_container_width=True)
            st.subheader("Eliminar un archivo y sus datos derivados")
            choice = st.selectbox("Archivo", [(r["id"], r["archivo"]) for r in rows], format_func=lambda x: f"{x[0]} · {x[1]}")
            if st.checkbox("Confirmo que quiero borrarlo (no se puede deshacer)") and st.button("Eliminar"):
                n = delete_source(conn, choice[0])
                st.success(f"Eliminado ({n} archivo/s, con sus mensajes y el original guardado).")
                st.rerun()
    with tab_msgs:
        q = st.text_input("Buscar texto (ignora acentos y mayúsculas)")
        c = st.columns(3)
        speaker = c[0].selectbox("Quién", ["todos", "user", "assistant", "contact"])
        origin = c[1].selectbox("Origen", ["todos", "chatgpt", "claude", "whatsapp", "email", "nota"])
        only_active = c[2].checkbox("Solo rama activa", value=True)
        sql = ("SELECT m.sent_at AS fecha, m.speaker AS quien, m.modality AS modalidad, m.text AS texto, "
               "c.title AS conversacion, s.original_name AS archivo FROM messages m "
               "JOIN conversations c ON c.id=m.conversation_id JOIN sources s ON s.id=m.source_id WHERE 1=1")
        args = []
        if q.strip():
            sql += " AND m.id IN (SELECT rowid FROM messages_fts WHERE messages_fts MATCH ?)"
            args.append(_fts_query(q))
        if speaker != "todos":
            sql += " AND m.speaker=?"
            args.append(speaker)
        if origin != "todos":
            sql += " AND c.platform=?"
            args.append(origin)
        if only_active:
            sql += " AND m.on_active_branch=1"
        sql += " ORDER BY m.sent_at IS NULL, m.sent_at LIMIT 500"
        data = [dict(r) for r in conn.execute(sql, args).fetchall()]
        st.caption(f"{len(data)} resultado(s) (máximo 500). Los mensajes sin fecha no se ubican en el tiempo.")
        if data:
            st.dataframe(pd.DataFrame(data), hide_index=True, use_container_width=True)
