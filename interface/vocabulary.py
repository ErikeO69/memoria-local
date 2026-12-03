"""Pantalla Vocabulario: descubre palabras y frases parecidas a las tuyas."""
import pandas as pd
import streamlit as st

from ai import jobs
from ai.worker import models_from
from core import classifier, discovery
from interface.ai_center import get_store
from core.normalizer import fold

START_ALL = "(todas las palabras del tema)"


def render(conn):
    classifier.ensure_seed(conn)
    st.title("Vocabulario")
    st.caption("Busca en TUS mensajes palabras y frases que podrían referirse a lo mismo que una palabra tuya: "
               "variantes y faltas de ortografía, jerga que aparece en contextos parecidos y expresiones muy "
               "frecuentes cuando hablas del tema. Sugiere, no decide: revisa los ejemplos antes de agregar.")
    labels = classifier.category_labels(conn)
    keys = list(labels)
    c = st.columns(3)
    cat_label = c[0].selectbox("Tema (categoría)", list(labels.values()), index=keys.index("consumo"))
    cat = keys[list(labels.values()).index(cat_label)]
    singles = sorted({r["term"] for r in conn.execute(
        "SELECT term FROM keywords WHERE category_key=? AND active=1", (cat,)) if len(r["term"].split()) == 1})
    start = c[1].selectbox("Palabra de partida", [START_ALL] + singles)
    free = c[2].text_input("…o escribe otra palabra (ej. proyecto)")
    c2 = st.columns(2)
    min_count = c2[0].slider("Mínimo de veces que la dijiste", 1, 10, 2)
    min_score = c2[1].slider("Qué tan parecida (0.1 amplio, 0.5 estricto)", 0.1, 0.8, 0.25, 0.05)

    if st.button("Buscar palabras parecidas", type="primary"):
        seeds = [free.strip()] if free.strip() else ([start] if start != START_ALL else None)
        label = (seeds[0] if seeds else f"el tema {cat_label}")
        with st.spinner("Analizando tus mensajes…"):
            st.session_state["vocab"] = (cat, discovery.discover(conn, cat, seeds, min_count, min_score), label)
    if "vocab" not in st.session_state:
        return
    cat, res, label = st.session_state["vocab"]
    verdicts = get_store().vocab_verdicts(label)
    m = st.columns(2)
    m[0].metric("Mensajes tuyos analizados", res.messages)
    m[1].metric("Que mencionan el tema", res.topic_messages)
    for w in res.warnings:
        st.warning(w)
    if res.seeds_missing:
        st.caption("No aparecen en tus mensajes: " + ", ".join(res.seeds_missing))

    st.subheader("Palabras posibles")
    if not res.words:
        st.info("No encontré candidatas con esos ajustes. Prueba bajar el mínimo de veces o la exigencia.")
    else:
        df = pd.DataFrame(res.words)[["palabra", "score", "contexto", "parecido", "asociacion", "mensajes",
                                      "en_tema", "primera", "ultima", "motivos"]]
        df["ia"] = [(verdicts.get(p) or {}).get("veredicto", "") for p in df["palabra"]]
        df["significado (IA)"] = [(verdicts.get(p) or {}).get("significado", "") for p in df["palabra"]]
        df.insert(0, "agregar", False)
        edited = st.data_editor(df, hide_index=True, use_container_width=True, key="vocab_words",
                                disabled=[x for x in df.columns if x != "agregar"])
        chosen = edited.loc[edited["agregar"], "palabra"].tolist()
        if st.button("Preparar opinión de la IA (Qwen) sobre las mejores 20"):
            store = get_store()
            plan = jobs.plan_vocab_job(store, label, res.words, 20)
            jid = jobs.create_from_plan(store, models_from({r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}), plan)
            st.success(f"Tarea #{jid} preparada ({jobs.fmt_eta(plan['est'])}). Inícila en «Centro de IA» → Tareas.")
        pick = st.selectbox("Ver ejemplos reales de", [w["palabra"] for w in res.words])
        for ex in next(w for w in res.words if w["palabra"] == pick)["ejemplos"]:
            st.markdown(f"- `{ex['fecha'] or 's/f'}` {ex['texto']}")
        if st.button(f"Agregar {len(chosen)} palabra(s) a «{labels[cat]}»", disabled=not chosen):
            n = discovery.add_discovered(conn, cat, chosen)
            st.success(f"{n} agregada(s) como palabras clave activas. Vuelve a ejecutar el Análisis para usarlas.")
            del st.session_state["vocab"]
            st.rerun()

    st.subheader("Frases frecuentes en el tema")
    if res.phrases:
        pf = pd.DataFrame(res.phrases)
        pf.insert(0, "agregar", False)
        ped = st.data_editor(pf, hide_index=True, use_container_width=True, key="vocab_phr",
                             disabled=[x for x in pf.columns if x != "agregar"])
        pchosen = ped.loc[ped["agregar"], "frase"].tolist()
        if st.button(f"Agregar {len(pchosen)} frase(s)", disabled=not pchosen):
            n = discovery.add_discovered(conn, cat, pchosen)
            st.success(f"{n} agregada(s). Vuelve a ejecutar el Análisis.")
            del st.session_state["vocab"]
            st.rerun()
        st.caption("Muchas serán frases comunes de tu forma de hablar (como «me siento»): agrega solo las que "
                   "de verdad señalen el tema.")
    else:
        st.caption("Sin frases destacadas con estos datos.")
