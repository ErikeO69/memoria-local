"""Normalización de texto, huellas y clasificación simple de modalidad."""
import hashlib
import unicodedata

from config import LONG_PASTE_CHARS

_REPLACE = {"\u202f": " ", "\u00a0": " ", "\u200e": "", "\u200f": "", "\ufeff": ""}


def clean(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    for k, v in _REPLACE.items():
        text = text.replace(k, v)
    return text.replace("\r\n", "\n").replace("\r", "\n")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def key_hash(*parts) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def classify_modality(text: str, speaker: str, kind: str = "text") -> str:
    """Heurística determinista y provisional; la IA la afinará en etapas posteriores.

    texto_pegado: probable contenido ajeno copiado. pregunta: formulación interrogativa.
    nota_propia: nota o correo propio. indeterminado: requiere revisión.
    """
    if speaker != "user":
        return "no_aplica"
    if kind == "nota":
        return "nota_propia"
    t = text.strip()
    if len(t) > LONG_PASTE_CHARS or t.count("\n") > 25 or "```" in t:
        return "texto_pegado"
    if t.endswith("?") or t.startswith("¿"):
        return "pregunta"
    return "indeterminado"


def fold(text: str) -> str:
    """Minúsculas y sin acentos (conserva la ñ). Sirve para comparar sin importar acentos ni mayúsculas."""
    s = text.lower().replace("ñ", "\u0001")
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return s.replace("\u0001", "ñ")
