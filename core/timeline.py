"""Cronología: ordena acontecimientos sin inventar fechas.

Cada fila distingue la fecha del hecho (la que dice el texto) de la fecha de mención (cuándo lo escribiste).
Si no hay fecha del hecho, la fila se coloca por fecha de mención y se marca como tal.
"""
from core import classifier

STATUS_LABELS = {"pendiente": "Pendiente", "declarado": "Declarado", "confirmado": "Confirmado",
                 "contradictorio": "Contradictorio", "hipotesis": "Hipótesis", "descartado": "Descartado"}


# Sugerencia derivada del tipo que detectó la IA (la decide el código, no el modelo). No es vinculante.
AI_SUGGESTION = {"relato_propio": "Declarado", "pregunta": "Descartar/Hipótesis", "hipotetico": "Hipótesis",
                 "cita_ajena": "Descartar", "consejo_ia": "Descartar", "otro": "Revisar"}


def fmt_date(d) -> str:
    p, f, t = d["precision"], d["date_from"], d["date_to"]
    if p == "sin_año" or not f:
        return f"{d['raw_expression']} (año desconocido)"
    base = {"exacta": f, "mes": f[:7] + " (mes)", "año": f[:4] + " (año)"}.get(p, f"{f} → {t} (aprox.)")
    return base + (" · deducido" if d["inferred"] else "")


def _overlap(a, b) -> bool:
    return a[0] <= b[1] and b[0] <= a[1]


def _dates_by_event(conn, ids):
    out = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        q = ",".join("?" * len(chunk))
        for r in conn.execute(f"SELECT * FROM event_dates WHERE event_id IN ({q}) ORDER BY date_from", chunk):
            out.setdefault(r["event_id"], []).append(dict(r))
    return out


def build_timeline(conn, statuses=None, categories=None, min_conf=0.0, text=None, only_dated=False,
                   order="fecha", ai_hints_fn=None) -> list:
    sql, args = "SELECT * FROM events WHERE confidence >= ?", [min_conf]
    if statuses:
        sql += f" AND status IN ({','.join('?' * len(statuses))})"
        args += list(statuses)
    if categories:
        sql += f" AND category_key IN ({','.join('?' * len(categories))})"
        args += list(categories)
    if text:
        sql += " AND (description LIKE ? OR notes LIKE ?)"
        args += [f"%{text}%"] * 2
    events = conn.execute(sql, args).fetchall()
    labels = classifier.category_labels(conn)
    dates = _dates_by_event(conn, [e["id"] for e in events])
    hints = ai_hints_fn([e["id"] for e in events]) if ai_hints_fn else {}
    rows = []
    for e in events:
        ds = dates.get(e["id"], [])
        ranged = [d for d in ds if d["date_from"]]
        mention = (e["first_mention_at"] or "")[:10] or None
        if ranged:
            kind, start = "hecho", min(d["date_from"] for d in ranged)
            end = max(d["date_to"] for d in ranged)
            prec = min(ranged, key=lambda d: d["date_from"])["precision"]
        elif mention:
            kind, start, end, prec = "mención", mention, mention, "mención"
        else:
            kind, start, end, prec = "sin fecha", None, None, ""
        firm = [(d["date_from"], d["date_to"]) for d in ranged if d["precision"] in ("exacta", "mes", "año")]
        conflict = any(not _overlap(firm[i], firm[j]) for i in range(len(firm)) for j in range(i + 1, len(firm)))
        if only_dated and kind != "hecho":
            continue
        rows.append({
            "id": e["id"], "desde": start, "hasta": end, "fecha_tipo": kind, "precision": prec,
            "fechas": " | ".join(fmt_date(d) for d in ds), "versiones": len({(d["date_from"], d["date_to"], d["raw_expression"]) for d in ds}),
            "en_conflicto": conflict, "mencion": mention, "categoria": labels.get(e["category_key"], e["category_key"]),
            "category_key": e["category_key"], "descripcion": e["description"], "estado": STATUS_LABELS[e["status"]],
            "status": e["status"], "confianza": e["confidence"], "mensajes": e["n_messages"],
            "ia": (hints.get(e["id"]) or {}).get("sugerencia", ""), "ia_tipo": (hints.get(e["id"]) or {}).get("tipo", "")})
    if order == "confianza":
        rows.sort(key=lambda r: (-r["confianza"], r["desde"] or "9999"))
    else:
        rows.sort(key=lambda r: (r["desde"] is None, r["desde"] or "", r["id"]))
    return rows
