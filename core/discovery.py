"""Descubrimiento de vocabulario: propone palabras y frases que dices sobre un tema.

Combina tres señales (todo local, sin IA):
  1. Parecido de escritura/sonido (variantes, plurales, faltas: "kristal", "cristales").
  2. Contexto: palabras que aparecen rodeadas de las mismas palabras que la de partida
     ("fumó crico" ~ "fumó cristal"), aunque no se escriban parecido.
  3. Asociación al tema: palabras y frases mucho más frecuentes en los mensajes donde aparece el tema.
Solo usa mensajes tuyos. Propone, no decide: tú revisas los ejemplos antes de agregar nada.
"""
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from core import classifier
from core.analyzer import snippet
from core.normalizer import fold
from database import db

STOPWORDS = frozenset("""
de la el en y a los las un una unos unas que se por con para su sus al del lo le les me mi mis te tu tus nos
nuestro nuestra es son soy eres era eran fue fui ser estar esta este esto estoy estas estan estaba esos esas
ese esa eso hay he has ha han hemos haber hago hace hacer hizo tengo tiene tienes tener tenia tuve voy vas va
vamos van ir iba pero porque como cuando donde quien cual cuales mas menos muy tan tanto mucho mucha muchos
muchas poco poca pocos pocas todo toda todos todas nada algo alguien nadie otro otra otros otras mismo misma
ya aun todavia siempre nunca tambien tampoco solo sola solos sino si no ni o u e entonces pues bueno bien mal
asi aqui alli alla aca ahi hoy ayer manana ahora luego despues antes durante desde hasta entre sobre bajo ante
tras sin segun cada cosa cosas vez veces dia dias ver veo vi dijo digo dice decir puedo puede puedes poder
quiero quiere queria querer creo cree sabes sabe saber ok jaja jajaja jeje haha gracias hola favor oye
vale claro tipo medio parte forma manera momento tiempo lado cuenta lugar estaba estuvo estado estoy
sido siendo seria sea sean seria podria podria debo debe deberia ellos ellas nosotros usted ustedes
eso esto aquello esas estos estas ese
""".split())
_TOKEN = re.compile(r"[a-zñ0-9]+")
_LAUGH = re.compile(r"^(?:ja|je|ji|jo|ju|ha|he){2,}s*$")


def tokenize(folded: str) -> list:
    return _TOKEN.findall(folded)


def usable(tok: str) -> bool:
    return (len(tok) >= 3 and tok not in STOPWORDS and not tok.isdigit() and not tok.startswith("http")
            and not _LAUGH.match(tok))


def phonetic(word: str) -> str:
    w = fold(word).replace("ch", "ĉ")
    w = re.sub(r"qu(?=[ei])", "k", w)
    w = re.sub(r"gu(?=[ei])", "g", w)
    w = re.sub(r"g(?=[ei])", "j", w)
    w = re.sub(r"c(?=[ei])", "s", w).replace("c", "k").replace("z", "s")
    w = w.replace("v", "b").replace("ll", "y").replace("x", "ks").replace("w", "u").replace("ñ", "ny").replace("h", "")
    return re.sub(r"(.)\1+", r"\1", w.replace("ĉ", "ch"))


def ortho_similarity(a: str, b: str) -> float:
    if a == b:
        return 1.0
    best = SequenceMatcher(None, a, b).ratio()
    pa, pb = phonetic(a), phonetic(b)
    best = max(best, 1.0 if pa == pb else SequenceMatcher(None, pa, pb).ratio())
    short = min(len(a), len(b))
    if short >= 4 and (a in b or b in a):
        best = max(best, 0.8)
    common = 0
    for x, y in zip(a, b):
        if x != y:
            break
        common += 1
    if common >= 3 and common >= 0.5 * short:
        best = max(best, 0.6)
    return best


def _llr(k1, n1, k2, n2) -> float:
    """Razón de verosimilitud (G de Dunning), solo cuando k1/n1 > k2/n2: cuánto más frecuente es en el tema."""
    if n1 <= 0 or n2 <= 0 or k1 / n1 <= k2 / n2:
        return 0.0

    def ll(k, n, p):
        return (k * math.log(p) if k else 0.0) + ((n - k) * math.log(1 - p) if n - k else 0.0)
    p1, p2, p = k1 / n1, k2 / n2, (k1 + k2) / (n1 + n2)
    return max(0.0, 2 * (ll(k1, n1, p1) + ll(k2, n2, p2) - ll(k1, n1, p) - ll(k2, n2, p)))


def _cosine(u: dict, v: dict) -> float:
    if not u or not v:
        return 0.0
    if len(u) > len(v):
        u, v = v, u
    dot = sum(x * v.get(k, 0.0) for k, x in u.items())
    nu, nv = math.sqrt(sum(x * x for x in u.values())), math.sqrt(sum(x * x for x in v.values()))
    return dot / (nu * nv) if nu and nv else 0.0


@dataclass
class DiscoveryResult:
    words: list = field(default_factory=list)
    phrases: list = field(default_factory=list)
    messages: int = 0
    topic_messages: int = 0
    seeds_found: list = field(default_factory=list)
    seeds_missing: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def discover(conn, category="consumo", seeds=None, min_count=2, min_score=0.25, include_pasted=False,
             window=3, max_words=80, max_phrases=30, n_features=3000) -> DiscoveryResult:
    classifier.ensure_seed(conn)
    res = DiscoveryResult()
    if seeds:
        seed_terms = [s.strip() for s in seeds if s.strip()]
        matchers = [classifier.Matcher(category, s, classifier.term_regex(fold(s).strip()), 1.0) for s in seed_terms]
    else:
        matchers = classifier.build_matchers(conn, {category})
        seed_terms = sorted({m.term for m in matchers})
    if not matchers:
        res.warnings.append("No hay palabras de partida activas para este tema.")
        return res
    known = set()
    for r in conn.execute("SELECT term_norm FROM keywords"):
        known.update(t for t in tokenize(r["term_norm"]) if usable(t))
    seed_single = [fold(s).strip() for s in seed_terms if len(tokenize(fold(s))) == 1]
    for s in seed_terms:
        known.update(t for t in tokenize(fold(s)) if usable(t))

    # ---- pasada 1: corpus propio (solo mensajes del usuario, rama activa)
    sql = "SELECT id, sent_at, text FROM messages WHERE speaker='user' AND on_active_branch=1"
    if not include_pasted:
        sql += " AND modality != 'texto_pegado'"
    docs, df, df_in, tf = [], Counter(), Counter(), Counter()
    bg_df, bg_in = Counter(), Counter()
    seen_at = {}
    examples = defaultdict(list)
    n_topic = 0
    for row in conn.execute(sql + " ORDER BY id"):
        folded = fold(row["text"])
        topic = bool(classifier.match_text(folded, matchers))
        n_topic += topic
        all_toks = tokenize(folded)
        toks = [t for t in all_toks if usable(t)]
        docs.append(toks)
        for t in set(toks):
            df[t] += 1
            if topic:
                df_in[t] += 1
            if len(examples[t]) < 3:
                examples[t].append(row["id"])
            lo, hi = seen_at.get(t, (row["sent_at"], row["sent_at"]))
            if row["sent_at"]:
                lo = min(x for x in (lo, row["sent_at"]) if x)
                hi = max(x for x in (hi, row["sent_at"]) if x)
            seen_at[t] = (lo, hi)
        tf.update(toks)
        bigr = {(a, b) for a, b in zip(all_toks, all_toks[1:])
                if (usable(a) or usable(b)) and len(a) >= 2 and len(b) >= 2 and not (a in STOPWORDS and b in STOPWORDS)}
        bg_df.update(bigr)
        if topic:
            bg_in.update(bigr)
    T, T_in = len(docs), n_topic
    res.messages, res.topic_messages = T, T_in
    if T_in < 3:
        res.warnings.append(f"Solo {T_in} mensaje(s) tuyos mencionan el tema: los resultados serán pobres.")
    res.seeds_found = [s for s in seed_single if tf.get(s)]
    res.seeds_missing = [s for s in seed_single if not tf.get(s)]
    if T == 0:
        return res

    # ---- vocabulario candidato y características de contexto
    common = {t for t, c in df.items() if c / T > 0.2}
    cands = {t for t, c in tf.items() if c >= min_count and t not in known and t not in common}
    feats = {t for t, _ in tf.most_common(n_features * 2) if t not in common}
    feats = set(sorted(feats, key=lambda t: -tf[t])[:n_features])
    target = cands | set(res.seeds_found)
    ctx, fcount, N = defaultdict(Counter), Counter(), 0
    for toks in docs:
        n = len(toks)
        for i, t in enumerate(toks):
            if t not in target:
                continue
            for j in range(max(0, i - window), min(n, i + window + 1)):
                if j != i and toks[j] in feats:
                    ctx[t][toks[j]] += 1
                    fcount[toks[j]] += 1
                    N += 1

    def ppmi(tok):
        row = ctx.get(tok)
        if not row:
            return {}
        cw, v = sum(row.values()), {}
        for f, c in row.items():
            p = math.log(c * N / (cw * fcount[f]))
            if p > 0:
                v[f] = p
        return v

    seed_vec = defaultdict(float)
    for s in res.seeds_found:
        for f, x in ppmi(s).items():
            seed_vec[f] += x

    # ---- puntuación de palabras
    scored = []
    for t in cands:
        cw = sum(ctx[t].values()) if t in ctx else 0
        c_sim = _cosine(ppmi(t), seed_vec) * (cw / (cw + 10)) if seed_vec else 0.0
        o_sim, o_seed = 0.0, None
        for s in seed_single:
            if abs(len(s) - len(t)) <= 0.6 * max(len(s), len(t)) and \
                    SequenceMatcher(None, s, t).real_quick_ratio() >= 0.5:
                v = ortho_similarity(s, t)
                if v > o_sim:
                    o_sim, o_seed = v, s
        z = _llr(df_in[t], T_in, df[t] - df_in[t], T - T_in) if T_in else 0.0
        assoc = min(1.0, z / 25) if df_in[t] >= 2 else 0.0
        score = 0.45 * c_sim + 0.30 * (o_sim if o_sim >= 0.6 else 0) + 0.25 * assoc
        if score >= min_score and (c_sim >= 0.2 or o_sim >= 0.72 or z >= 9):
            why = []
            if o_sim >= 0.6:
                why.append(f"se escribe/suena parecido a «{o_seed}» ({o_sim:.2f})")
            if c_sim >= 0.15:
                why.append(f"aparece en contextos parecidos ({c_sim:.2f})")
            if z >= 6 and df_in[t] >= 2:
                why.append(f"aparece mucho en mensajes sobre el tema ({df_in[t]} de {df[t]})")
            scored.append({"palabra": t, "score": round(score, 3), "contexto": round(c_sim, 2),
                           "parecido": round(o_sim, 2), "asociacion": round(assoc, 2),
                           "mensajes": df[t], "en_tema": df_in[t], "motivos": "; ".join(why),
                           "primera": (seen_at[t][0] or "")[:10], "ultima": (seen_at[t][1] or "")[:10],
                           "_ids": examples[t]})
    scored.sort(key=lambda r: -r["score"])
    res.words = scored[:max_words]

    # ---- frases (asociación al tema)
    phr = []
    for (a, b), n_in in bg_in.items():
        if n_in < max(3, min_count) or a in known or b in known:
            continue
        z = _llr(n_in, T_in, bg_df[(a, b)] - n_in, T - T_in)
        if z >= 9:
            phr.append({"frase": f"{a} {b}", "fuerza": round(z, 1), "mensajes": bg_df[(a, b)], "en_tema": n_in})
    phr.sort(key=lambda r: -r["fuerza"])
    res.phrases = phr[:max_phrases]

    # ---- ejemplos reales (fragmento alrededor de la palabra)
    ids = {i for r in res.words for i in r["_ids"]}
    texts = {}
    for k in range(0, len(ids), 500):
        chunk = list(ids)[k:k + 500]
        for r in conn.execute(f"SELECT id, text, sent_at FROM messages WHERE id IN ({','.join('?' * len(chunk))})", chunk):
            texts[r["id"]] = (r["text"], r["sent_at"])
    for r in res.words:
        ex = []
        for mid in r.pop("_ids"):
            text, sent = texts.get(mid, ("", None))
            f = fold(text)
            m = re.search(rf"(?<!\w){re.escape(r['palabra'])}(?!\w)", f)
            pos = m.start() if (m and len(f) == len(text)) else 0
            ex.append({"message_id": mid, "fecha": (sent or "")[:10], "texto": snippet(text, pos, 110)})
        r["ejemplos"] = ex
    return res


def add_discovered(conn, category: str, terms, weight: float = 0.5) -> int:
    """Agrega los términos elegidos a la lista de palabras clave (origen «descubierto»)."""
    n = 0
    for t in terms:
        t = t.strip()
        if t:
            n += conn.execute("INSERT OR IGNORE INTO keywords(category_key,term,term_norm,weight,active,source) "
                              "VALUES(?,?,?,?,1,'descubierto')", (category, t, fold(t).strip(), weight)).rowcount
    conn.commit()
    return n
