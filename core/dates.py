"""Extracción determinista de fechas en español. Nunca inventa: si no hay base, no devuelve fecha."""
import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

from core.normalizer import fold

MONTHS = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
          "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
_MONTH = "|".join(MONTHS)
NUM = {"un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7,
       "ocho": 8, "nueve": 9, "diez": 10, "once": 11, "doce": 12}
VAGUE = {"unos", "unas", "varios", "varias", "algunos", "algunas", "muchos", "muchas", "bastantes"}
UNIT_DAYS = {"dia": 1.0, "semana": 7.0, "mes": 30.4375, "ano": 365.25}
# rango (lejos, cerca) en unidades para cantidades vagas ("hace varios meses")
VAGUE_RANGE = {"dia": (14, 3), "semana": (8, 2), "mes": (12, 2), "ano": (6, 2)}
_PREP = r"(?:en|desde|hasta|durante|por|de|el mes de|finales de|principios de|mediados de)"
_YEAR_CTX = re.compile(r"(?:en|del|de|desde|hasta|durante|ano|año|para|por|finales de|principios de|mediados de)\s+$")
_NOT_YEAR_UNIT = re.compile(r"\s*(?:pesos|dolares|dlls|usd|mxn|mil|%|km|kg|mg|gramos|g\b|ml|euros)")


@dataclass
class DateRef:
    date_from: Optional[str]
    date_to: Optional[str]
    precision: str                 # exacta | mes | año | relativa | sin_año
    raw: str
    inferred: bool = False         # año o formato deducido del contexto
    anchor: Optional[str] = None


def _mrange(y, m):
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def _unit(u):
    return "dia" if u.startswith("dia") else "semana" if u.startswith("sem") else "mes" if u.startswith("mes") else "ano"


def extract_dates(text: str, anchor: Optional[date]) -> list:
    t = fold(text)
    spans, found = [], []
    A = anchor.isoformat() if anchor else None

    def free(s, e):
        return not any(s < b and a < e for a, b in spans)

    def add(s, e, ref):
        spans.append((s, e))
        found.append((s, ref))

    def ref(d1, d2, prec, raw, inferred=False):
        return DateRef(d1.isoformat() if d1 else None, d2.isoformat() if d2 else None, prec, raw, inferred, A)

    # 1) ISO yyyy-mm-dd
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", t):
        try:
            d = date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            continue
        add(m.start(), m.end(), ref(d, d, "exacta", m[0]))
    # 2) dd/mm/aaaa (día primero; si el 2.º número > 12 se interpreta mes/día)
    for m in re.finditer(r"(?<![\d/-])(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})(?![\d/-])", t):
        if not free(m.start(), m.end()):
            continue
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        y += 2000 if y < 100 else 0
        day, mon, amb = (b, a, False) if (b > 12 >= a) else (a, b, a <= 12 and b <= 12)
        try:
            d = date(y, mon, day)
        except ValueError:
            continue
        add(m.start(), m.end(), ref(d, d, "exacta", m[0], inferred=amb))
    # 3) "10 de agosto [de 2025]"
    for m in re.finditer(rf"\b(\d{{1,2}}) de ({_MONTH})(?: (?:de|del) (\d{{4}}))?\b", t):
        if not free(m.start(), m.end()):
            continue
        day, mon = int(m[1]), MONTHS[m[2]]
        if m[3]:
            y, inf = int(m[3]), False
        elif anchor:
            y, inf = anchor.year, True
        else:
            add(m.start(), m.end(), ref(None, None, "sin_año", m[0]))
            continue
        try:
            d = date(y, mon, day)
        except ValueError:
            continue
        if inf and anchor and d > anchor:
            d = date(y - 1, mon, day) if (mon != 2 or day != 29) else d
        add(m.start(), m.end(), ref(d, d, "exacta", m[0], inferred=inf))
    # 4) "en agosto [de 2025]" / "agosto 2025"
    for m in re.finditer(rf"(?:\b({_PREP})\s+)?\b({_MONTH})\b(?:\s+(?:de|del)\s+(\d{{4}})|\s+(\d{{4}}))?", t):
        if not free(m.start(), m.end()):
            continue
        year = m[3] or m[4]
        if not (m[1] or year):
            continue
        mon = MONTHS[m[2]]
        if year:
            d1, d2 = _mrange(int(year), mon)
            add(m.start(), m.end(), ref(d1, d2, "mes", m[0].strip()))
        elif anchor:
            y = anchor.year if mon <= anchor.month else anchor.year - 1
            d1, d2 = _mrange(y, mon)
            add(m.start(), m.end(), ref(d1, d2, "mes", m[0].strip(), inferred=True))
        else:
            add(m.start(), m.end(), ref(None, None, "sin_año", m[0].strip()))
    # 5) relativas (requieren fecha del mensaje como ancla)
    if anchor:
        for m in re.finditer(r"\bhace (?:(\d+|un|una|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce)|"
                             r"(unos|unas|varios|varias|algunos|algunas|muchos|muchas|bastantes|un par de)) "
                             r"(dias?|semanas?|mes(?:es)?|a[nñ]os?)\b", t):
            if not free(m.start(), m.end()):
                continue
            u = _unit(m[3])
            if m[2] and m[2] != "un par de":
                far, near = VAGUE_RANGE[u]
                d1, d2 = anchor - timedelta(days=far * UNIT_DAYS[u]), anchor - timedelta(days=near * UNIT_DAYS[u])
            else:
                n = 2 if m[2] else (int(m[1]) if m[1].isdigit() else NUM[m[1]])
                c, h = n * UNIT_DAYS[u], UNIT_DAYS[u] / 2
                d1, d2 = anchor - timedelta(days=c + h), anchor - timedelta(days=max(c - h, 0))
            add(m.start(), m.end(), ref(d1, d2, "relativa", m[0]))
        for pat, fn in (
            (r"\bhace poco\b", lambda: (anchor - timedelta(days=45), anchor, "relativa")),
            (r"\banteayer\b|\bantier\b", lambda: (anchor - timedelta(days=2),) * 2 + ("relativa",)),
            (r"\bayer\b", lambda: (anchor - timedelta(days=1),) * 2 + ("relativa",)),
            (r"\bla semana pasada\b", lambda: (anchor - timedelta(days=14), anchor - timedelta(days=7), "relativa")),
            (r"\bel mes pasado\b", lambda: _mrange(anchor.year - (anchor.month == 1), anchor.month - 1 or 12) + ("relativa",)),
            (r"\bel ano pasado\b|\bel año pasado\b", lambda: (date(anchor.year - 1, 1, 1), date(anchor.year - 1, 12, 31), "relativa")),
            (r"\beste ano\b|\beste año\b", lambda: (date(anchor.year, 1, 1), date(anchor.year, 12, 31), "año")),
        ):
            for m in re.finditer(pat, t):
                if free(m.start(), m.end()):
                    d1, d2, prec = fn()
                    add(m.start(), m.end(), ref(d1, d2, prec, m[0]))
    # 6) año suelto con contexto ("en 2023")
    for m in re.finditer(r"(?<![\d.,/-])((?:19[5-9]|20[0-4])\d)(?![\d.,/-])", t):
        if not free(m.start(), m.end()):
            continue
        if not _YEAR_CTX.search(t[max(0, m.start() - 25):m.start()]) or _NOT_YEAR_UNIT.match(t[m.end():m.end() + 12]):
            continue
        y = int(m[1])
        add(m.start(), m.end(), ref(date(y, 1, 1), date(y, 12, 31), "año", m[0]))
    return [r for _, r in sorted(found, key=lambda x: x[0])]
