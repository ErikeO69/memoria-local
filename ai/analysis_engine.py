"""Análisis con IA. La IA PROPONE: escribe solo en ai.db; la base principal se abre en solo lectura.

Toda opinión debe citar literalmente un mensaje de USUARIO por su id; si no se puede verificar, se descarta.
"""
import re
from dataclasses import dataclass

from ai import prompts
from ai.ollama_client import extract_json
from core import classifier, verifier
from core.normalizer import fold, key_hash
from core.timeline import fmt_date

TIPOS = {"relato_propio", "pregunta", "hipotetico", "cita_ajena", "consejo_ia", "otro"}
RELACIONES = {"contradice", "repite", "continua", "sin_relacion"}
VEREDICTOS = {"si", "probable", "no", "incierto"}
FAMILIAS = {
    "dejar": r"\b(deje|dejo|dejar|dejando|abstinen\w+|sin consumir|sobri\w+|limpi[oa]|desintoxic\w+)\b",
    "empezar": r"\b(empece|empezar|empezo|comence|comenzar|primera vez|inicie)\b",
    "recaer": r"\b(reca[ií]\w*|volvi a|otra vez)\b",
    "tratamiento": r"\b(clinica|internar\w*|internamiento|rehabilitaci\w+|tratamiento|terapia|psicolog\w+|psiquiatr\w+)\b",
}
NUM_PREDICT = {"evento": 500, "vocab": 300, "relacion": 2000}


@dataclass
class Outcome:
    status: str            # judged | rejected | error | cached | stopped
    reason: str = ""
    tps: float = 0.0


def _norm(s: str) -> str:
    return " ".join(fold(s).split())


def verify_ref(quote, msg_id, msgs: dict) -> bool:
    """La cita debe estar (literal, sin importar acentos/espacios) en el mensaje de USUARIO con ese id."""
    try:
        text = msgs.get(int(msg_id))
    except (TypeError, ValueError):
        return False
    if text is None or not isinstance(quote, str):
        return False
    parts = [_norm(p.strip(" \"'«»“”")) for p in re.split(r"…|\.\.\.", quote) if p.strip(" \"'«»“”")]
    hay = _norm(text)
    return bool(parts) and all(len(p) >= 8 and p in hay for p in parts)


def _ask(client, model, prompt, kind, json_mode, should_stop, num_thread):
    msgs = [{"role": "system", "content": prompts.SYSTEM}, {"role": "user", "content": prompt}]
    res = None
    for _ in range(2):                                   # un reintento si el JSON viene roto
        res = client.chat(model, msgs, json_mode=json_mode, num_predict=NUM_PREDICT[kind], num_ctx=4096,
                          num_thread=num_thread, should_stop=should_stop)
        if res.stopped:
            return None, res, "detenido"
        if res.truncated:
            return None, res, "truncado"                 # el razonamiento agotó el límite: no se reintenta a ciegas
        try:
            return extract_json(res.text), res, None
        except ValueError:
            msgs += [{"role": "assistant", "content": res.text[:400]},
                     {"role": "user", "content": "Responde únicamente con el JSON pedido, sin texto adicional."}]
    return None, res, "json_invalido"


# ---------------------------------------------------------------- fragmentos
def event_fragment(conn, eid, max_sources=3, max_key=900, max_ctx=220):
    """Solo el mensaje clave y 1 de contexto a cada lado; nunca la conversación completa."""
    d = verifier.event_detail(conn, eid, context=1)
    lines, user = [], {}
    for s in d["sources"][:max_sources]:
        for c in s["context"]:
            who = {"user": "USUARIO", "assistant": "IA"}.get(c["speaker"], "OTRA PERSONA")
            key = c["id"] == s["message_id"]
            if c["speaker"] == "user":
                user[c["id"]] = c["text"]
            lines.append(f"[M{c['id']}] {who}: {c['text'][:max_key if key else max_ctx]}" + (" <- CLAVE" if key else ""))
        lines.append("---")
    return "\n".join(lines), user, d["event"]


def _date_text(conn, eid):
    ds = [dict(r) for r in conn.execute("SELECT * FROM event_dates WHERE event_id=?", (eid,))]
    ev = conn.execute("SELECT first_mention_at FROM events WHERE id=?", (eid,)).fetchone()
    return (" | ".join(fmt_date(d) for d in ds) if ds else "sin fecha en el texto") + \
        f"; escrito el {(ev['first_mention_at'] or 'fecha desconocida')[:10]}"


# ---------------------------------------------------------- 1) Qwen: acontecimientos
def judge_event(conn, store, client, model, eid, should_stop=None, num_thread=None) -> Outcome:
    text, user_msgs, ev = event_fragment(conn, eid)
    ihash = key_hash(prompts.PROMPT_VERSION, model, ev["category_key"], text)
    if store.cached("evento", str(eid), model, prompts.PROMPT_VERSION, ihash):
        return Outcome("cached")
    labels = classifier.category_labels(conn)
    out, res, err = _ask(client, model, prompts.EVENT.format(categoria=labels.get(ev["category_key"]), bloques=text),
                         "evento", True, should_stop, num_thread)
    if err == "detenido":
        return Outcome("stopped")
    if err:
        store.save("evento", str(eid), model, prompts.PROMPT_VERSION, ihash, None, False, err, tps=res.tokens_per_s)
        return Outcome("error", err, res.tokens_per_s)
    ok = (out.get("tipo") in TIPOS and isinstance(out.get("resumen"), str)
          and isinstance(out.get("es_declaracion_personal"), bool)
          and isinstance(out.get("confianza"), (int, float)) and 0 <= out["confianza"] <= 1)
    if not ok:
        reason = "esquema_invalido"
    elif not verify_ref(out.get("cita_literal"), out.get("mensaje_id"), user_msgs):
        reason = "cita_no_verificada"
    else:
        store.save("evento", str(eid), model, prompts.PROMPT_VERSION, ihash, out, True,
                   refs=[int(out["mensaje_id"])], tps=res.tokens_per_s)
        return Outcome("judged", tps=res.tokens_per_s)
    store.save("evento", str(eid), model, prompts.PROMPT_VERSION, ihash, out, False, reason, tps=res.tokens_per_s)
    return Outcome("rejected", reason, res.tokens_per_s)


# ---------------------------------------------- 2) DeepSeek: relaciones y contradicciones
def _overlap(a, b):
    return a[0] <= b[1] and b[0] <= a[1]


def candidate_pairs(conn, category=None, max_pairs=5) -> list:
    """Casos complejos (los decide el código): mismo verbo (dejar, empezar, recaer, tratamiento) en dos
    acontecimientos; primero los que tienen fechas del hecho que no coinciden."""
    sql, args = "SELECT id FROM events WHERE status != 'descartado'", []
    if category:
        sql, args = sql + " AND category_key=?", [category]
    fam, ranges = {}, {}
    for e in conn.execute(sql + " ORDER BY confidence DESC LIMIT 1500", args):
        texts = " ".join(fold(r["text"]) for r in conn.execute(
            "SELECT m.text FROM event_sources es JOIN messages m ON m.id=es.message_id WHERE es.event_id=?", (e["id"],)))
        f = {k for k, rx in FAMILIAS.items() if re.search(rx, texts)}
        if f:
            fam[e["id"]] = f
            ranges[e["id"]] = [(d["date_from"], d["date_to"]) for d in conn.execute(
                "SELECT date_from, date_to FROM event_dates WHERE event_id=? AND date_from IS NOT NULL "
                "AND precision IN ('exacta','mes','año')", (e["id"],))]
    ids, pairs = sorted(fam), []
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            shared = fam[a] & fam[b]
            if shared:
                clash = any(not _overlap(x, y) for x in ranges[a] for y in ranges[b])
                pairs.append((2 * clash + len(shared), a, b, clash, sorted(shared)))
    pairs.sort(key=lambda p: (-p[0], p[1], p[2]))
    return [{"a": a, "b": b, "motivo": ("fechas del hecho distintas; " if clash else "") + "mismo tema: " + ", ".join(sh)}
            for _, a, b, clash, sh in pairs[:max_pairs]]


def judge_pair(conn, store, client, model, pair, should_stop=None, num_thread=None) -> Outcome:
    a, b = pair["a"], pair["b"]
    ta, ua, ea = event_fragment(conn, a, max_sources=2)
    tb, ub, _ = event_fragment(conn, b, max_sources=2)
    ihash = key_hash(prompts.PROMPT_VERSION, model, ta, tb)
    key = f"{a}-{b}"
    if store.cached("relacion", key, model, prompts.PROMPT_VERSION, ihash):
        return Outcome("cached")
    labels = classifier.category_labels(conn)
    out, res, err = _ask(client, model, prompts.PAIR.format(
        categoria=labels.get(ea["category_key"]), fecha_a=_date_text(conn, a), texto_a=ta,
        fecha_b=_date_text(conn, b), texto_b=tb), "relacion", False, should_stop, num_thread)
    if err == "detenido":
        return Outcome("stopped")
    if err:
        store.save("relacion", key, model, prompts.PROMPT_VERSION, ihash, None, False, err, tps=res.tokens_per_s)
        return Outcome("error", err, res.tokens_per_s)
    rel = out.get("relacion")
    if rel not in RELACIONES:
        store.save("relacion", key, model, prompts.PROMPT_VERSION, ihash, out, False, "esquema_invalido", tps=res.tokens_per_s)
        return Outcome("rejected", "esquema_invalido", res.tokens_per_s)
    if rel == "sin_relacion":
        store.save("relacion", key, model, prompts.PROMPT_VERSION, ihash, out, True, tps=res.tokens_per_s)
        return Outcome("judged", tps=res.tokens_per_s)
    if not (verify_ref(out.get("cita_a"), out.get("mensaje_id_a"), ua) and verify_ref(out.get("cita_b"), out.get("mensaje_id_b"), ub)):
        store.save("relacion", key, model, prompts.PROMPT_VERSION, ihash, out, False, "cita_no_verificada", tps=res.tokens_per_s)
        return Outcome("rejected", "cita_no_verificada", res.tokens_per_s)
    store.save("relacion", key, model, prompts.PROMPT_VERSION, ihash, out, True,
               refs=[int(out["mensaje_id_a"]), int(out["mensaje_id_b"])], tps=res.tokens_per_s)
    store.add_link(a, b, rel, str(out.get("razon", ""))[:400], out["cita_a"], out["cita_b"],
                   int(out["mensaje_id_a"]), int(out["mensaje_id_b"]), model)
    return Outcome("judged", tps=res.tokens_per_s)


def resolve_link(conn, store, link_id: int, accept: bool) -> None:
    """ACCIÓN HUMANA (usa la conexión de escritura). Aceptar una contradicción marca ambos como
    'contradictorio' y conserva las dos versiones; no se elige ninguna."""
    link = next((l for l in store.links() if l["id"] == link_id), None)
    if link is None:
        raise ValueError("Relación inexistente.")
    store.set_link_status(link_id, "aceptada" if accept else "rechazada")
    if accept and link["relation"] == "contradice":
        for me, other in ((link["event_a"], link["event_b"]), (link["event_b"], link["event_a"])):
            verifier.set_status(conn, me, "contradictorio", f"Contradicción aceptada con #{other}")


# ------------------------------------------------------------ 3) Qwen: vocabulario
def judge_word(store, client, model, item, should_stop=None, num_thread=None) -> Outcome:
    ex = item.get("ejemplos") or []
    shown = {int(e["message_id"]): e["texto"] for e in ex}
    text = "\n".join(f"[M{e['message_id']}] {e['texto']}" for e in ex) or "(sin ejemplos)"
    key = f"{item['semilla']}>{item['palabra']}"
    ihash = key_hash(prompts.PROMPT_VERSION, model, text)
    if store.cached("vocab", key, model, prompts.PROMPT_VERSION, ihash):
        return Outcome("cached")
    out, res, err = _ask(client, model, prompts.VOCAB.format(semilla=item["semilla"], palabra=item["palabra"], ejemplos=text),
                         "vocab", True, should_stop, num_thread)
    if err == "detenido":
        return Outcome("stopped")
    if err:
        store.save("vocab", key, model, prompts.PROMPT_VERSION, ihash, None, False, err, tps=res.tokens_per_s)
        return Outcome("error", err, res.tokens_per_s)
    try:
        ok = out.get("veredicto") in VEREDICTOS and isinstance(out.get("significado"), str) and int(out.get("mensaje_id")) in shown
    except (TypeError, ValueError):
        ok = False
    store.save("vocab", key, model, prompts.PROMPT_VERSION, ihash, out, ok, None if ok else "esquema_o_referencia_invalida",
               refs=[int(out["mensaje_id"])] if ok else None, tps=res.tokens_per_s)
    return Outcome("judged" if ok else "rejected", "" if ok else "esquema_o_referencia_invalida", res.tokens_per_s)
