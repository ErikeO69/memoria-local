import io
import json
import atexit
import shutil
import tempfile
import zipfile

from core.importer import Importer
from database import db


def make_importer(own_names=("Usuario",), own_emails=("yo@example.com",), tz="America/Mexico_City"):
    tmp = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, tmp, True)
    conn = db.connect(":memory:")
    imp = Importer(conn, own_names, own_emails, tz, originals_dir=tmp)
    return imp, conn


def chatgpt_export(extra_msg=False):
    """Conversación sintética con una rama alternativa, voz y un mensaje de sistema."""
    def node(i, parent, role, parts, ts, ctype="text", children=()):
        return {"id": i, "parent": parent, "children": list(children),
                "message": None if role is None else {
                    "id": i, "author": {"role": role}, "create_time": ts, "metadata": {},
                    "content": {"content_type": ctype, "parts": parts}}}
    m = {
        "root": node("root", None, None, [], 0, children=["s"]),
        "s": node("s", "root", "system", [""], 1715000000.0, children=["u1"]),
        "u1": node("u1", "s", "user", ["Hola, prueba uno"], 1715000100.0, children=["a1", "a1b"]),
        "a1": node("a1", "u1", "assistant", ["Respuesta activa"], 1715000200.0, children=["u2"]),
        "a1b": node("a1b", "u1", "assistant", ["Respuesta alternativa"], 1715000150.0),
        "u2": node("u2", "a1", "user", [{"content_type": "audio_transcription", "text": "dicho por voz"},
                                        {"content_type": "audio_asset_pointer"}],
                   1715000300.0, ctype="multimodal_text", children=["u3"] if extra_msg else []),
    }
    cur = "u2"
    if extra_msg:
        m["u3"] = node("u3", "u2", "user", ["mensaje nuevo"], 1715000400.0)
        cur = "u3"
    return json.dumps([{"id": "c1", "conversation_id": "c1", "title": "Prueba", "create_time": 1715000000.0,
                        "update_time": 1715000400.0, "current_node": cur, "mapping": m}]).encode()


WHATSAPP = (
    "27/9/2026, 5:05\u202fp.\u202fm. - Los mensajes están cifrados de extremo a extremo.\n"
    "27/9/2026, 5:05\u202fp.\u202fm. - Usuario: ¿Nos vemos hoy?\n"
    "27/9/2026, 5:06\u202fp.\u202fm. - Contacto: Sí, llego tarde\ny paso por pan\n"
    "27/9/2026, 5:07\u202fp.\u202fm. - Contacto: <Multimedia omitido>\n"
    "28/9/2026, 12:10\u202fa.\u202fm. - Contacto: ya dormí\n"
).encode("utf-8")


def make_zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return buf.getvalue()


def chatgpt_custom(msgs, conv_id="c2"):
    """msgs: lista de (rol, texto, epoch). Conversación lineal."""
    mapping, parent = {"root": {"id": "root", "parent": None, "children": [], "message": None}}, "root"
    for i, (role, text, ts) in enumerate(msgs):
        nid = f"n{i}"
        mapping[nid] = {"id": nid, "parent": parent, "children": [],
                        "message": {"id": nid, "author": {"role": role}, "create_time": ts, "metadata": {},
                                    "content": {"content_type": "text", "parts": [text]}}}
        mapping[parent]["children"].append(nid)
        parent = nid
    return json.dumps([{"id": conv_id, "conversation_id": conv_id, "title": "Conv", "create_time": msgs[0][2],
                        "update_time": msgs[-1][2], "current_node": parent, "mapping": mapping}]).encode()
