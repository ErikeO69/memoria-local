"""Extractores: convierten cada formato en conversaciones y mensajes normalizados."""
import email
import json
import mailbox
import re
import tempfile
from collections import Counter
from datetime import datetime, timezone, timedelta
from email import policy
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from core.normalizer import clean, classify_modality, key_hash
from database.models import ParsedConversation, ParsedMessage

# ---------------------------------------------------------------- utilidades

def iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_from_str(value) -> str | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def decode_bytes(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def get_tz(name: str):
    try:
        return ZoneInfo(name), None
    except Exception:
        return timezone.utc, f"Zona horaria '{name}' no disponible; se usó UTC."


# ------------------------------------------------------------------ ChatGPT

def parse_chatgpt(data: list) -> list:
    convs = []
    for c in data:
        mapping = c.get("mapping") or {}
        chain, cur, seen = [], c.get("current_node"), set()
        while cur and cur in mapping and cur not in seen:
            seen.add(cur)
            chain.append(cur)
            cur = mapping[cur].get("parent")
        chain.reverse()
        active = set(chain)
        others = sorted((k for k in mapping if k not in active),
                        key=lambda k: ((mapping[k].get("message") or {}).get("create_time") or 0))
        pc = ParsedConversation(
            platform="chatgpt", ext_id=c.get("conversation_id") or c.get("id"),
            title=c.get("title"),
            created_at=iso_utc(c["create_time"]) if c.get("create_time") else None,
            updated_at=iso_utc(c["update_time"]) if c.get("update_time") else None)
        omitted = Counter()
        for branch, nodes in ((1, chain), (0, others)):
            for nid in nodes:
                msg = mapping[nid].get("message")
                if not msg:
                    continue
                role = (msg.get("author") or {}).get("role")
                if role not in ("user", "assistant"):
                    omitted[f"rol_{role}"] += 1
                    continue
                if (msg.get("metadata") or {}).get("is_visually_hidden_from_conversation"):
                    omitted["oculto"] += 1
                    continue
                content = msg.get("content") or {}
                if content.get("content_type") not in ("text", "multimodal_text"):
                    omitted[f"tipo_{content.get('content_type')}"] += 1
                    continue
                texts, kind = [], "text"
                for p in content.get("parts") or []:
                    if isinstance(p, str):
                        if p.strip():
                            texts.append(p)
                    elif isinstance(p, dict):
                        if p.get("content_type") == "audio_transcription" and str(p.get("text", "")).strip():
                            texts.append(p["text"])
                            kind = "voz"
                        elif "image" in str(p.get("content_type")):
                            omitted["imagen"] += 1
                        else:
                            omitted["audio_o_adjunto"] += 1
                text = clean("\n".join(texts)).strip()
                if not text:
                    omitted["vacio"] += 1
                    continue
                ts = msg.get("create_time")
                ext = msg.get("id") or nid
                pc.messages.append(ParsedMessage(
                    speaker=role, text=text, sent_at=iso_utc(ts) if ts else None,
                    author_label=role, kind=kind,
                    modality=classify_modality(text, role, kind),
                    ext_id=ext, dedupe_key=f"chatgpt:{ext}", on_active_branch=branch))
        pc.omitted = dict(omitted)
        convs.append(pc)
    return convs


# ------------------------------------------------------------------- Claude

def parse_claude(data: list) -> list:
    convs = []
    for c in data:
        pc = ParsedConversation(
            platform="claude", ext_id=c.get("uuid"), title=c.get("name"),
            created_at=iso_from_str(c.get("created_at")), updated_at=iso_from_str(c.get("updated_at")))
        omitted = Counter()
        for m in c.get("chat_messages") or []:
            sender = m.get("sender")
            speaker = {"human": "user", "assistant": "assistant"}.get(sender)
            if not speaker:
                omitted[f"rol_{sender}"] += 1
                continue
            blocks = [b.get("text", "") for b in (m.get("content") or [])
                      if isinstance(b, dict) and b.get("type") == "text"]
            text = clean("\n".join(blocks) if blocks else (m.get("text") or "")).strip()
            if m.get("attachments") or m.get("files"):
                omitted["adjuntos"] += len(m.get("attachments") or []) + len(m.get("files") or [])
            if not text:
                omitted["vacio"] += 1
                continue
            ext = m.get("uuid") or key_hash(pc.ext_id, len(pc.messages), text)
            pc.messages.append(ParsedMessage(
                speaker=speaker, text=text, sent_at=iso_from_str(m.get("created_at")),
                author_label=sender, modality=classify_modality(text, speaker),
                ext_id=ext, dedupe_key=f"claude:{ext}"))
        pc.omitted = dict(omitted)
        convs.append(pc)
    return convs


# ----------------------------------------------------------------- WhatsApp

_TIME = r"(\d{1,2}):(\d{2})(?::(\d{2}))?(?: ?([ap])\.? ?m\.?)?"
_ANDROID = re.compile(rf"^(\d{{1,2}})/(\d{{1,2}})/(\d{{2,4}}),? {_TIME} - (.*)$", re.I)
_IOS = re.compile(rf"^\[(\d{{1,2}})/(\d{{1,2}})/(\d{{2,4}}),? {_TIME}\] (.*)$", re.I)
_MEDIA = re.compile(r"^<?(multimedia omitido|media omitted|imagen omitida|video omitido|audio omitido|"
                    r"sticker omitido|documento omitido|gif omitido)>?$", re.I)
_DELETED = re.compile(r"^(se elimin[óo] este mensaje|eliminaste este mensaje|"
                      r"this message was deleted|you deleted this message)\.?$", re.I)


def _wa_header(line: str):
    return _ANDROID.match(line) or _IOS.match(line)


def looks_like_whatsapp(text: str) -> bool:
    lines = [clean(l) for l in text.split("\n")[:60]]
    return sum(1 for l in lines if _wa_header(l)) >= 2


def parse_whatsapp(text: str, title: str, own_names=(), tz_name="America/Mexico_City") -> list:
    tz, tz_warning = get_tz(tz_name)
    own = {n.casefold().strip() for n in own_names if n.strip()}
    entries, warnings, preamble = [], [], 0
    for line in clean(text).split("\n"):
        m = _wa_header(line)
        if m:
            entries.append({"g": m.groups(), "raw": line[:m.start(m.lastindex)].strip(" -"), "lines": [m.group(m.lastindex)]})
        elif entries:
            entries[-1]["lines"].append(line)
        elif line.strip():
            preamble += 1
    if tz_warning:
        warnings.append(tz_warning)
    if preamble:
        warnings.append(f"{preamble} línea(s) antes del primer mensaje fueron ignoradas.")

    firsts = [int(e["g"][0]) for e in entries]
    seconds = [int(e["g"][1]) for e in entries]
    if any(a > 12 for a in firsts):
        day_first = True
    elif any(b > 12 for b in seconds):
        day_first = False
    else:
        day_first = True
        if entries:
            warnings.append("Formato de fecha ambiguo (día/mes o mes/día); se asumió día/mes.")

    pc = ParsedConversation(platform="whatsapp", ext_id=f"wa:{title}", title=title)
    omitted, occ = Counter(), Counter()
    for e in entries:
        a, b, yy, hh, mi, ss, ap = e["g"][:7]
        day, month = (int(a), int(b)) if day_first else (int(b), int(a))
        year = int(yy) + (2000 if len(yy) == 2 else 0)
        hour = int(hh)
        if ap:
            if ap.lower() == "p" and hour < 12:
                hour += 12
            elif ap.lower() == "a" and hour == 12:
                hour = 0
        try:
            local = datetime(year, month, day, hour, int(mi), int(ss or 0), tzinfo=tz)
        except ValueError:
            omitted["fecha_invalida"] += 1
            continue
        sent = local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        body = "\n".join(e["lines"]).rstrip("\n")
        am = re.match(r"^([^:\n]{1,60}): (.*)$", body, re.S)
        if not am:
            omitted["sistema"] += 1
            continue
        author, msg = am.group(1).strip(), am.group(2).strip()
        if not msg:
            omitted["vacio"] += 1
        elif _MEDIA.match(msg):
            omitted["multimedia_omitida"] += 1
        elif _DELETED.match(msg):
            omitted["mensaje_eliminado"] += 1
        else:
            speaker = "user" if author.casefold() in own else "contact"
            k = (sent, author, msg)
            occ[k] += 1
            pc.messages.append(ParsedMessage(
                speaker=speaker, text=msg, sent_at=sent, sent_at_raw=e["raw"], author_label=author,
                modality=classify_modality(msg, speaker),
                dedupe_key="wa:" + key_hash(title, sent, author, msg, occ[k])))
    if pc.messages:
        pc.created_at = pc.messages[0].sent_at
        pc.updated_at = pc.messages[-1].sent_at
    if entries and not own:
        warnings.append("No hay 'nombre propio' configurado: todos los mensajes quedaron como 'contact'. "
                        "Indica tu nombre en WhatsApp en Configuración.")
    pc.omitted, pc.warnings = dict(omitted), warnings
    return [pc]


def whatsapp_title(filename: str) -> str:
    stem = Path(filename).stem
    return re.sub(r"^(Chat de WhatsApp con|WhatsApp Chat with)\s*", "", stem, flags=re.I).strip() or stem


# -------------------------------------------------------------------- Notas

def parse_note(text: str, name: str) -> list:
    text = clean(text).strip()
    pc = ParsedConversation(platform="nota", ext_id=key_hash("nota", name, text), title=Path(name).stem)
    if text:
        pc.messages.append(ParsedMessage(
            speaker="user", text=text, sent_at=None, author_label="nota", kind="nota",
            modality="nota_propia", dedupe_key="nota:" + key_hash(name, text)))
    return [pc]


# ------------------------------------------------------------------- Correo

def _html_to_text(html: str) -> str:
    try:
        from bs4 import BeautifulSoup
        return BeautifulSoup(html, "html.parser").get_text("\n")
    except ImportError:
        return re.sub(r"<[^>]+>", " ", html)


def parse_email_bytes(raw: bytes, own_emails=()) -> ParsedConversation | None:
    msg = email.message_from_bytes(raw, policy=policy.default)
    body = msg.get_body(preferencelist=("plain", "html"))
    text = body.get_content() if body is not None else ""
    if body is not None and body.get_content_type() == "text/html":
        text = _html_to_text(text)
    text = clean(text).strip()
    sent = None
    if msg["date"]:
        try:
            sent = parsedate_to_datetime(str(msg["date"])).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (TypeError, ValueError):
            sent = None
    sender = parseaddr(str(msg["from"] or ""))[1].lower()
    own = {e.lower().strip() for e in own_emails if e.strip()}
    speaker = "user" if sender in own else "contact"
    mid = str(msg["message-id"] or "").strip() or key_hash(raw)
    subject = str(msg["subject"] or "").strip()
    pc = ParsedConversation(platform="email", ext_id=mid, title=subject or "(sin asunto)", created_at=sent, updated_at=sent)
    attachments = sum(1 for _ in msg.iter_attachments())
    if attachments:
        pc.omitted["adjuntos"] = attachments
    if text:
        full = f"{subject}\n\n{text}" if subject else text
        pc.messages.append(ParsedMessage(
            speaker=speaker, text=full, sent_at=sent, sent_at_raw=str(msg["date"] or "") or None,
            author_label=sender or None, kind="correo",
            modality="nota_propia" if speaker == "user" else "no_aplica",
            ext_id=mid, dedupe_key="mail:" + key_hash(mid)))
    return pc


def parse_mbox(data: bytes, own_emails=()) -> list:
    convs = []
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "box.mbox"
        path.write_bytes(data)
        box = mailbox.mbox(str(path))
        try:
            for key in box.keys():
                pc = parse_email_bytes(box.get_bytes(key), own_emails)
                if pc:
                    convs.append(pc)
        finally:
            box.close()
    return convs


# --------------------------------------------------------------- Despachador

def parse_file(name: str, data: bytes, own_names=(), own_emails=(), tz_name="America/Mexico_City"):
    """Devuelve (origen, conversaciones). Lanza ValueError si el formato no se reconoce."""
    ext = Path(name).suffix.lower()
    if ext == ".json":
        obj = json.loads(decode_bytes(data))
        items = obj if isinstance(obj, list) else obj.get("conversations") if isinstance(obj, dict) else None
        if isinstance(items, list) and items and isinstance(items[0], dict):
            if "mapping" in items[0]:
                return "chatgpt", parse_chatgpt(items)
            if "chat_messages" in items[0]:
                return "claude", parse_claude(items)
        if isinstance(items, list) and not items:
            return "desconocido", []
        keys = sorted(items[0].keys())[:8] if isinstance(items, list) and items and isinstance(items[0], dict) else "?"
        raise ValueError(f"Estructura JSON no reconocida (claves: {keys}).")
    if ext in (".txt", ".md"):
        text = decode_bytes(data)
        if ext == ".txt" and looks_like_whatsapp(text):
            return "whatsapp", parse_whatsapp(text, whatsapp_title(name), own_names, tz_name)
        return "nota", parse_note(text, name)
    if ext == ".eml":
        pc = parse_email_bytes(data, own_emails)
        return "email", [pc] if pc else []
    if ext == ".mbox":
        return "email", parse_mbox(data, own_emails)
    raise ValueError(f"Formato no soportado: {ext}")
