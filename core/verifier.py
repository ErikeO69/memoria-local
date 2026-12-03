"""Verificación humana: ningún acontecimiento pasa a 'confirmado' sin una acción explícita tuya."""
from datetime import datetime, timezone

from core.timeline import STATUS_LABELS

STATUSES = list(STATUS_LABELS)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(conn, event_id, action, old=None, new=None, note=None):
    conn.execute("INSERT INTO reviews(event_id,at,action,old_status,new_status,note) VALUES(?,?,?,?,?,?)",
                 (event_id, _now(), action, old, new, note))


def set_status(conn, event_id: int, status: str, note: str = None) -> None:
    if status not in STATUSES:
        raise ValueError(f"Estado no válido: {status}")
    row = conn.execute("SELECT status FROM events WHERE id=?", (event_id,)).fetchone()
    if row is None:
        raise ValueError("Acontecimiento inexistente.")
    conn.execute("UPDATE events SET status=?, reviewed_at=? WHERE id=?", (status, _now(), event_id))
    _log(conn, event_id, "estado", row["status"], status, note)
    conn.commit()


def bulk_set_status(conn, event_ids, status: str, note: str = None) -> int:
    for i in event_ids:
        set_status(conn, int(i), status, note)
    return len(list(event_ids))


def update_event(conn, event_id: int, description=None, category_key=None, notes=None) -> None:
    cur = conn.execute("SELECT description, category_key, notes FROM events WHERE id=?", (event_id,)).fetchone()
    if cur is None:
        raise ValueError("Acontecimiento inexistente.")
    new = (description if description is not None else cur["description"],
           category_key or cur["category_key"], notes if notes is not None else cur["notes"])
    conn.execute("UPDATE events SET description=?, category_key=?, notes=?, reviewed_at=? WHERE id=?",
                 new + (_now(), event_id))
    _log(conn, event_id, "editar", note="descripción/categoría/notas")
    conn.commit()


def add_date(conn, event_id: int, date_from, date_to, precision: str, raw: str = "manual") -> None:
    conn.execute("INSERT OR IGNORE INTO event_dates(event_id,message_id,date_from,date_to,precision,raw_expression,source) "
                 "VALUES(?,NULL,?,?,?,?,'manual')", (event_id, date_from, date_to or date_from, precision, raw))
    _log(conn, event_id, "fecha_agregada", note=f"{precision}: {date_from} → {date_to or date_from}")
    conn.commit()


def remove_date(conn, date_id: int) -> None:
    row = conn.execute("SELECT event_id, raw_expression, date_from FROM event_dates WHERE id=?", (date_id,)).fetchone()
    if row:
        conn.execute("DELETE FROM event_dates WHERE id=?", (date_id,))
        _log(conn, row["event_id"], "fecha_quitada", note=f"{row['raw_expression']} ({row['date_from']})")
        conn.commit()


def create_manual_event(conn, description: str, category_key: str, status: str = "declarado",
                        date_from=None, date_to=None, precision="exacta") -> int:
    if not description.strip():
        raise ValueError("La descripción no puede estar vacía.")
    eid = conn.execute(
        "INSERT INTO events(category_key,description,status,confidence,origin,created_at,reviewed_at) "
        "VALUES(?,?,?,1.0,'manual',?,?)", (category_key, description.strip(), status, _now(), _now())).lastrowid
    _log(conn, eid, "creado_manual", None, status)
    conn.commit()
    if date_from:
        add_date(conn, eid, date_from, date_to, precision)
    return eid


def event_detail(conn, event_id: int, context: int = 2) -> dict:
    e = conn.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
    if e is None:
        raise ValueError("Acontecimiento inexistente.")
    sources = []
    for s in conn.execute(
            "SELECT es.message_id, es.fragment, es.matched_terms, m.text, m.sent_at, m.seq, m.conversation_id, "
            "c.title, src.original_name FROM event_sources es JOIN messages m ON m.id=es.message_id "
            "JOIN conversations c ON c.id=m.conversation_id JOIN sources src ON src.id=m.source_id "
            "WHERE es.event_id=? ORDER BY m.sent_at IS NULL, m.sent_at, m.id", (event_id,)):
        ctx = conn.execute(
            "SELECT id, speaker, text, sent_at, seq FROM messages WHERE conversation_id=? AND on_active_branch=1 "
            "AND seq BETWEEN ? AND ? ORDER BY seq", (s["conversation_id"], s["seq"] - context, s["seq"] + context)).fetchall()
        sources.append({**dict(s), "context": [dict(c) for c in ctx]})
    return {"event": dict(e),
            "dates": [dict(d) for d in conn.execute("SELECT * FROM event_dates WHERE event_id=? ORDER BY date_from", (event_id,))],
            "sources": sources,
            "reviews": [dict(r) for r in conn.execute("SELECT * FROM reviews WHERE event_id=? ORDER BY id", (event_id,))]}
