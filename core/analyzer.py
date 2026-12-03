"""Análisis determinista (Nivel A): detecta menciones por palabras clave y fechas.

Reglas fundamentales:
- Solo se analizan mensajes del usuario (speaker='user') en la rama activa. Lo que dice la IA
  o la otra persona nunca se convierte en un hecho autobiográfico.
- Todo acontecimiento nace como 'pendiente'. Este módulo jamás toca uno ya revisado.
- Es idempotente: volver a ejecutarlo no duplica nada.
"""
import re
from dataclasses import dataclass
from datetime import datetime, timezone, date

from config import DEFAULT_TIMEZONE
from core import classifier
from core.dates import extract_dates
from core.extractor import get_tz
from core.normalizer import fold, key_hash

_FIRST_PERSON = re.compile(r"\b(yo|me|mi|mis|llevo|deje|dejo|recaigo|recai|estoy|soy|tengo|tuve|fui|quiero|quisiera|necesito|voy)\b")


@dataclass
class AnalysisSummary:
    scanned: int = 0
    with_hits: int = 0
    events_new: int = 0
    events_updated: int = 0
    events_protected: int = 0   # ya revisados: no se tocan
    events_removed: int = 0     # pendientes que ya no coinciden con las palabras activas
    dates: int = 0


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local_date(sent_at, tz):
    if not sent_at:
        return None
    dt = datetime.strptime(sent_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return dt.astimezone(tz).date()


def snippet(text: str, start: int, width: int = 150) -> str:
    s, e = max(0, start - width), min(len(text), start + width)
    frag = " ".join(text[s:e].split())
    return ("…" if s > 0 else "") + frag + ("…" if e < len(text) else "")


def run_analysis(conn, tz_name=DEFAULT_TIMEZONE, include_pasted=False, only_categories=None) -> AnalysisSummary:
    classifier.ensure_seed(conn)
    matchers = classifier.build_matchers(conn, only_categories)
    labels = classifier.category_labels(conn)
    tz, _ = get_tz(tz_name)
    summary = AnalysisSummary()

    sql = ("SELECT id, conversation_id, sent_at, text FROM messages "
           "WHERE speaker='user' AND on_active_branch=1")
    if not include_pasted:
        sql += " AND modality != 'texto_pegado'"
    groups = {}
    cur = conn.execute(sql + " ORDER BY id")
    while True:
        rows = cur.fetchmany(2000)
        if not rows:
            break
        for r in rows:
            summary.scanned += 1
            folded = fold(r["text"])
            hits = classifier.match_text(folded, matchers)
            if not hits:
                continue
            summary.with_hits += 1
            local = _local_date(r["sent_at"], tz)
            dates = extract_dates(r["text"], local)
            first_person = bool(_FIRST_PERSON.search(folded))
            for cat, hs in hits.items():
                pos = min(h[2] for h in hs) if len(folded) == len(r["text"]) else 0
                g = groups.setdefault((cat, r["conversation_id"], local.isoformat() if local else "sin_fecha"), [])
                g.append({"id": r["id"], "sent_at": r["sent_at"], "snip": snippet(r["text"], pos),
                          "terms": hs, "dates": dates, "fp": first_person})

    seen = set()
    try:
        for (cat, conv, day), msgs in groups.items():
            key = f"regla:{cat}:{conv}:{day}"
            seen.add(key)
            terms = {}
            for m in msgs:
                for t, w, _ in m["terms"]:
                    terms[t] = max(w, terms.get(t, 0))
            conf = min(0.95, max(terms.values()) + 0.1 * (len(terms) - 1) + (0.1 if any(m["fp"] for m in msgs) else 0))
            best = max(msgs, key=lambda m: max(w for _, w, _ in m["terms"]))
            desc = f"Mención de {labels.get(cat, cat).lower()}: «{best['snip']}»"[:260]
            sent = sorted(m["sent_at"] for m in msgs if m["sent_at"])
            row = conn.execute("SELECT id, status FROM events WHERE dedupe_key=?", (key,)).fetchone()
            if row and row["status"] != "pendiente":
                summary.events_protected += 1
                continue
            vals = (desc, round(conf, 2), ", ".join(sorted(terms)), len(msgs),
                    sent[0] if sent else None, sent[-1] if sent else None)
            if row:
                eid = row["id"]
                conn.execute("UPDATE events SET description=?, confidence=?, terms=?, n_messages=?, "
                             "first_mention_at=?, last_mention_at=? WHERE id=?", vals + (eid,))
                summary.events_updated += 1
            else:
                eid = conn.execute(
                    "INSERT INTO events(dedupe_key,category_key,conversation_id,description,confidence,terms,"
                    "n_messages,first_mention_at,last_mention_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (key, cat, conv) + vals + (_now(),)).lastrowid
                summary.events_new += 1
            for m in msgs:
                conn.execute("INSERT INTO event_sources(event_id,message_id,fragment,matched_terms) VALUES(?,?,?,?) "
                             "ON CONFLICT(event_id,message_id) DO UPDATE SET fragment=excluded.fragment, "
                             "matched_terms=excluded.matched_terms",
                             (eid, m["id"], m["snip"], ", ".join(t for t, _, _ in m["terms"])))
                for d in m["dates"]:
                    n = conn.execute(
                        "INSERT OR IGNORE INTO event_dates(event_id,message_id,date_from,date_to,precision,"
                        "raw_expression,anchor_date,inferred) VALUES(?,?,?,?,?,?,?,?)",
                        (eid, m["id"], d.date_from, d.date_to, d.precision, d.raw, d.anchor, int(d.inferred))).rowcount
                    summary.dates += n
        # pendientes automáticos que ya no coinciden (p. ej. palabra desactivada)
        scope = set(only_categories) if only_categories else set(labels)
        stale = [r["id"] for r in conn.execute(
            "SELECT id, dedupe_key, category_key FROM events WHERE origin='regla' AND status='pendiente'")
            if r["category_key"] in scope and r["dedupe_key"] not in seen]
        for eid in stale:
            conn.execute("DELETE FROM events WHERE id=?", (eid,))
        summary.events_removed = len(stale)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return summary
