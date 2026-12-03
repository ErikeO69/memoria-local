"""Categorías y palabras clave editables. Las listas viven en la base de datos."""
import re
from collections import namedtuple

from core.normalizer import fold
from database import db

Matcher = namedtuple("Matcher", "category term regex weight")

# (categoría, término, peso, activo, origen). Pesos bajos = términos ambiguos.
_USER_CONSUMO = [
    ("cristal", .8), ("droga", .6), ("drogas", .6), ("consumo", .5), ("consumir", .5), ("consumiendo", .5),
    ("marihuana", .8), ("mota", .8), ("metanfetamina", .8), ("meta", .3), ("coca", .4), ("cocaína", .8),
    ("adicto", .7), ("adicta", .7), ("adicción", .7), ("drogadicto", .7), ("diler", .7), ("deale", .7),
    ("en el consumo", .5), ("la del cristal más marihuana", .8), ("sustancias así", .5), ("mi diler", .7),
    ("mi diler me trae mi droga a casa", .8), ("llevar droga a la casa", .8),
    ("si tú fueras un adicto", .6), ("como vas degradandote", .5),
]
_USER_RECUP = [
    ("recaigo", .7), ("recaída", .7), ("recaer", .7), ("recaigo en las drogas", .8), ("internar", .6),
    ("internamiento", .6), ("quisiera estar en un manicomio", .7),
    ("alejarme de todo lo que conocí en un entorno donde no allá drogas", .8), ("cambiar de vida", .5),
    ("alejarme de mi amigo por siempre", .6), ("sin contacto con nd", .6), ("borrar mi vida completa", .6),
    ("cambiar de fon", .5), ("eso sería renacer", .6), ("descartar el acceso por completo", .7),
    ("dejar está vida que arruine completamente", .7), ("dejar esta vida completamente", .7),
    ("desintoxicación personal", .8), ("dejar la droga", .8), ("que te cambien", .3),
]
_BASE = {  # desactivados por defecto: se activan por categoría desde la app
    "familiar": ["mi mamá", "mi papá", "mi hermano", "mi hermana", "mi familia"],
    "laboral": ["me despidieron", "renuncié", "mi trabajo", "mi jefe"],
    "economica": ["deuda", "debo", "no tengo dinero"],
    "psicologica": ["ansiedad", "depresión", "paranoia"],
    "fisica": ["dolor", "insomnio", "temblores"],
    "social": ["mis amigos", "mi amigo"],
    "proyectos": ["mi libro", "documental", "mi proyecto"],
}


def seed_rows():
    rows = [("consumo", t, w, 1, "usuario") for t, w in _USER_CONSUMO]
    rows += [("recuperacion", t, w, 1, "usuario") for t, w in _USER_RECUP]
    for cat, terms in _BASE.items():
        rows += [(cat, t, .4, 0, "base") for t in terms]
    return rows


def ensure_seed(conn) -> None:
    if db.get_setting(conn, "keywords_seeded") or conn.execute("SELECT COUNT(*) FROM keywords").fetchone()[0]:
        return
    for cat, term, w, active, src in seed_rows():
        conn.execute("INSERT OR IGNORE INTO keywords(category_key,term,term_norm,weight,active,source) "
                     "VALUES(?,?,?,?,?,?)", (cat, term, fold(term).strip(), w, active, src))
    conn.commit()
    db.set_setting(conn, "keywords_seeded", "1")


def category_labels(conn) -> dict:
    return {r["key"]: r["label"] for r in conn.execute("SELECT key,label FROM categories ORDER BY position")}


def term_regex(term_norm: str):
    wildcard = term_norm.endswith("*")
    core = re.escape(term_norm.rstrip("*").strip()).replace(r"\ ", r"\s+")
    return re.compile(rf"(?<!\w){core}{r'\w*' if wildcard else ''}(?!\w)")


def build_matchers(conn, only_categories=None) -> list:
    out = []
    for r in conn.execute("SELECT category_key,term,term_norm,weight FROM keywords WHERE active=1"):
        if only_categories and r["category_key"] not in only_categories:
            continue
        if r["term_norm"].strip():
            out.append(Matcher(r["category_key"], r["term"], term_regex(r["term_norm"]), r["weight"]))
    return out


def match_text(folded: str, matchers) -> dict:
    """{categoría: [(término, peso, posición)]} sobre texto ya normalizado con fold()."""
    hits = {}
    for m in matchers:
        found = m.regex.search(folded)
        if found:
            hits.setdefault(m.category, []).append((m.term, m.weight, found.start()))
    return hits
