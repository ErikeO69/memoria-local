"""Pantalla Verificación (y detalle compartido con Acontecimientos)."""
import calendar
from datetime import date

import pandas as pd
import streamlit as st

from core import classifier, timeline, verifier
from interface.ai_center import get_store
from core.timeline import STATUS_LABELS, fmt_date

LABEL_TO_STATUS = {v: k for k, v in STATUS_LABELS.items()}


def render_detail(conn, event_id: int, editable: bool = True):
    d = verifier.event_detail(conn, event_id)
    store = get_store()
    e = d["event"]
    labels = classifier.category_labels(conn)
    st.markdown(f"**#{e['id']} · {labels.get(e['category_key'])} · confianza {e['confidence']:.2f} · {e['origin']}**")
    st.write(e["description"])
    hint = store.event_hints([event_id]).get(event_id)
    if hint:
        st.info(f"🤖 Opinión de la IA ({hint['modelo']}, no vinculante): **{hint['tipo']}** — {hint['resumen']} · "
                f"sugerencia: {hint['sugerencia']}. Cita verificada en el mensaje #{hint['mensaje_id']}: «{hint['cita']}»")
    for l in store.links():
        if event_id in (l["event_a"], l["event_b"]) and l["status"] != "rechazada":
            other = l["event_b"] if l["event_a"] == event_id else l["event_a"]
            st.warning(f"🤖 La IA propone que {l['relation']} con el acontecimiento #{other} ({l['status']}): {l['reason']} "
                       f"— A: «{l['quote_a']}» · B: «{l['quote_b']}»")
    if not editable:
        st.caption(f"Estado: {STATUS_LABELS[e['status']]}")
    else:
        status = st.selectbox("Estado", list(STATUS_LABELS.values()),
                              index=list(STATUS_LABELS).index(e["status"]), key=f"st_{event_id}")
        note = st.text_input("Nota de la revisión (opcional)", key=f"note_{event_id}")
        if st.button("Guardar estado", key=f"save_st_{event_id}"):
            verifier.set_status(conn, event_id, LABEL_TO_STATUS[status], note or None)
            st.rerun()
        with st.expander("Corregir descripción, categoría o notas"):
            desc = st.text_area("Descripción", e["description"], key=f"desc_{event_id}")
            cat = st.selectbox("Categoría", list(labels.values()),
                               index=list(labels).index(e["category_key"]), key=f"cat_{event_id}")
            notes = st.text_area("Notas", e["notes"] or "", key=f"notes_{event_id}")
            if st.button("Guardar cambios", key=f"save_ed_{event_id}"):
                verifier.update_event(conn, event_id, desc, {v: k for k, v in labels.items()}[cat], notes)
                st.rerun()

    st.markdown("**Fechas encontradas** (todas las versiones; el sistema no elige una)")
    if not d["dates"]:
        st.caption("Sin fecha en el texto. La cronología lo ubica por fecha de mención, marcado como tal.")
    for dt in d["dates"]:
        c = st.columns([6, 1])
        c[0].write(f"{fmt_date(dt)} · «{dt['raw_expression']}» · {dt['source']}")
        if editable and c[1].button("Quitar", key=f"rm_{dt['id']}"):
            verifier.remove_date(conn, dt["id"])
            st.rerun()
    if editable:
        with st.expander("Agregar una fecha"):
            prec = st.selectbox("Precisión", ["exacta", "mes", "año"], key=f"prec_{event_id}")
            picked = st.date_input("Fecha (para mes o año basta cualquier día de ese periodo)",
                                   value=date.today(), min_value=date(1950, 1, 1), key=f"dt_{event_id}")
            if st.button("Agregar fecha", key=f"add_dt_{event_id}"):
                if prec == "exacta":
                    a = b = picked
                elif prec == "mes":
                    a, b = picked.replace(day=1), picked.replace(day=calendar.monthrange(picked.year, picked.month)[1])
                else:
                    a, b = date(picked.year, 1, 1), date(picked.year, 12, 31)
                verifier.add_date(conn, event_id, a.isoformat(), b.isoformat(), prec)
                st.rerun()

    st.markdown(f"**Fuentes originales** ({len(d['sources'])})")
    for s in d["sources"]:
        with st.expander(f"{(s['sent_at'] or 'sin fecha')[:16]} · {s['title'] or ''} · {s['original_name']}"):
            st.caption(f"Términos: {s['matched_terms']}")
            for c in s["context"]:
                who = {"user": "Tú", "assistant": "IA", "contact": "Otra persona"}.get(c["speaker"], c["speaker"])
                mark = "**" if c["text"] == s["text"] else ""
                st.markdown(f"{mark}{who}:{mark} {c['text'][:1200]}")
    if d["reviews"]:
        st.markdown("**Historial de revisión**")
        st.dataframe(pd.DataFrame(d["reviews"])[["at", "action", "old_status", "new_status", "note"]],
                     hide_index=True, use_container_width=True)


def render(conn):
    st.title("Verificación")
    st.caption("Nada pasa a «Confirmado» sin tu acción. Selecciona varios para marcarlos en lote, o revisa uno por uno "
               "con su contexto original.")
    labels = classifier.category_labels(conn)
    inv = {v: k for k, v in labels.items()}
    c = st.columns(4)
    cats = c[0].multiselect("Categoría", list(labels.values()))
    sts = c[1].multiselect("Estado", list(STATUS_LABELS.values()), default=["Pendiente"])
    minc = c[2].slider("Confianza mínima", 0.0, 1.0, 0.0, 0.05)
    text = c[3].text_input("Contiene texto")
    hide_ai = st.checkbox("Ocultar los que la IA ve como pregunta, hipótesis o texto ajeno (no los descarta)")
    rows = timeline.build_timeline(conn, [LABEL_TO_STATUS[s] for s in sts] or None, [inv[x] for x in cats] or None,
                                   minc, text or None, order="confianza", ai_hints_fn=get_store().event_hints)
    if hide_ai:
        rows = [r for r in rows if r["ia_tipo"] in ("", "relato_propio", "otro")]
    st.caption(f"{len(rows)} acontecimiento(s)")
    if rows:
        df = pd.DataFrame(rows)[["id", "confianza", "categoria", "fecha_tipo", "desde", "descripcion", "estado",
                                 "versiones", "en_conflicto", "ia"]]
        df.insert(0, "sel", False)
        edited = st.data_editor(df, hide_index=True, use_container_width=True, key="queue",
                                disabled=[x for x in df.columns if x != "sel"])
        ids = edited.loc[edited["sel"], "id"].tolist()
        st.write(f"Seleccionados: {len(ids)}")
        b = st.columns(4)
        for col, (label, key) in zip(b, [("Declarado", "declarado"), ("Confirmado", "confirmado"),
                                         ("Hipótesis", "hipotesis"), ("Descartado", "descartado")]):
            if col.button(f"Marcar {label}", disabled=not ids, key=f"bulk_{key}"):
                verifier.bulk_set_status(conn, ids, key)
                st.rerun()
        st.divider()
        eid = st.selectbox("Revisar uno", [r["id"] for r in rows],
                           format_func=lambda i: f"#{i} · " + next(r["descripcion"][:90] for r in rows if r["id"] == i))
        render_detail(conn, eid, editable=True)
    with st.expander("Agregar un acontecimiento a mano"):
        desc = st.text_area("Descripción", key="man_desc")
        cat = st.selectbox("Categoría ", list(labels.values()), key="man_cat")
        stat = st.selectbox("Estado inicial", ["Declarado", "Confirmado", "Hipótesis"], key="man_status")
        if st.button("Crear acontecimiento"):
            try:
                verifier.create_manual_event(conn, desc, inv[cat], LABEL_TO_STATUS[stat])
                st.rerun()
            except ValueError as err:
                st.error(str(err))
