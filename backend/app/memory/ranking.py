"""
memory/ranking.py — recuperación híbrida de recuerdos (§4.17-2/3, F55, F56).

Piezas puras (sin base de datos ni red), para poder probarlas una a una:

  · `tokens` / `content_terms`: normalización (sin acentos, minúsculas) + raíz tosca de 6 letras
    («reunión»/«reuniones») + stopwords es/ca/en. Compara PALABRAS, no subcadenas
    («casa» ya no casa con «casamiento»).
  · `BM25`: Okapi sobre los textos candidatos.
  · `rrf`: fusión de rankings por posición (reciprocal rank fusion), sin mezclar escalas de coseno y BM25.
  · `time_range`: expansión temporal de la consulta («la semana pasada», «en septiembre», «fa dues setmanes»).
  · `recency_factor` / `importance_factor`: priors pequeños, nunca deciden por sí solos.
  · `decide_op`: nuevo / actualiza / duplicado entre un hecho y sus vecinos (heurística local; el modelo
    pequeño en segundo plano puede sustituirla con la misma interfaz).
"""
from __future__ import annotations

import calendar
import functools
import math
import re
import time
from collections import Counter
from dataclasses import dataclass

from app.core.bm25 import fold, idf as _idf, term_score

_STEM = 6
RRF_K = 60

_STOP = frozenset("""
de la el en y a los las del se por un una unos unas con no su al lo como mas pero sus le ya o este esta esto ese esa eso
que qué quien quienes cual cuales cuando cuanto cuantos donde como porque para sobre entre hasta desde muy sin tambien
mi mis tu tus te me yo tengo tiene tienes soy eres es son era fue ser estar esta estan hay
puedes puede puedo podria hacer haces hago haz dime dame cuanto cuanta
els les i amb per és son sóc ets del dels una uns unes aquest aquesta això allò quin quina quins quines on com quan
què qui meu meva meus meves teu teva seu seva jo tinc té tens ha han hem em et ens us
the of and to in is it you that for on are as with this have from or what when where who how my your do does did
me i am was were be been will would can could about
ahora ara now ya ja ayer ahir hoy avui mañana demà semana setmana mes mesos dias dies pasada passada pasado passat
vez vegada algo alguna algun
""".split())
# PERF-2/MEM: los tokens se comparan YA sin acentos (fold), así que la lista también: «qué», «és», «sóc», «això», «mañana»…
# no se quitaban nunca y contaban como contenido.
_STOP = frozenset(fold(w) for w in _STOP)


# AUD-MEM-10: raíces de predicados de poca información («se llama», «is called», «es diu», «favorito», «prefiero»). Un recuerdo
# que SOLO comparte una de estas con la pregunta no es pertinente si la pregunta trae otras palabras con contenido: «¿Cómo se
# llama mi gato?» traía «Mi perro se llama Luna» (recuerdo trampa) y el modelo respondía «Luna». Si la pregunta solo tiene
# palabras de este tipo («¿Cómo me llamo?»), cuentan como siempre.
WEAK_TERMS = frozenset({"llam", "llamad", "call", "nam", "nombr", "diu", "dic", "anomen", "favori", "favour", "prefer"})


def _plain(text: str) -> str:
    return fold(text)


def tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"\w+", _plain(text)) if len(w) >= 2]


# PERF-2/MEM: raíz = sin terminación flexiva frecuente (es/ca/en) y luego 6 letras. Con solo el corte a 6 letras, «vivo» y
# «vivía», «live» y «lived», «trabajo» y «trabajaba» eran palabras distintas: «¿En qué ciudad dije primero que vivía?» no
# encontraba «Vivo en Lyon» (0 resultados en las 26 preguntas temporales del banco de memoria).
_SUFIJOS = ("iendo", "ieron", "ando", "aban", "ing", "aba", "ian", "ed", "es", "as", "os", "ia", "an", "en", "s", "a", "e", "o")


def stem(w: str) -> str:
    if len(w) >= 4 and not w.isdigit():
        for suf in _SUFIJOS:
            if w.endswith(suf) and len(w) - len(suf) >= 3:
                w = w[: -len(suf)]
                break
    return w[:_STEM]


def _content_terms(text: str) -> tuple[str, ...]:
    return tuple(stem(w) for w in tokens(text) if w not in _STOP and not (w.isdigit() and len(w) < 2))


_content_terms_cached = functools.lru_cache(maxsize=16384)(_content_terms)


def content_terms(text: str) -> list[str]:
    """Raíces de las palabras con contenido (sin stopwords ni números sueltos de 1 cifra).
    PERF-ARCH 2: memoizada por texto. Cada escritura de un recuerdo invalida la caché de la tienda y la siguiente consulta recompone
    TODAS las filas (`_Row`: ~100 µs de normalizar+raíces por fila → 150 ms con 1 500 recuerdos); los textos no cambian, así que
    la reconstrucción pasa a ser casi solo la lectura de SQLite. Devuelve una lista nueva (el llamador puede modificarla)."""
    if not isinstance(text, str) or len(text) > 2000:
        return list(_content_terms(text))
    return list(_content_terms_cached(text))


class BM25:
    """Okapi BM25 sobre una lista de documentos (ya pequeños: hechos breves)."""

    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(content_terms(d)) for d in docs]
        self.len = [sum(c.values()) or 1 for c in self.tf]
        self.avg = (sum(self.len) / len(self.len)) if self.len else 1.0
        df: Counter = Counter()
        for c in self.tf:
            df.update(c.keys())
        n = len(docs)
        self.idf = {t: _idf(n, f) for t, f in df.items()}

    def score(self, query_terms: list[str]) -> list[float]:
        q = set(query_terms)
        out = []
        for tf, ln in zip(self.tf, self.len, strict=True):
            s = 0.0
            for t in q:
                s += term_score(self.idf.get(t, 0.0), tf.get(t, 0), ln, self.avg, self.k1, self.b)
            out.append(s)
        return out


def rrf(rankings: list[list[int]], k: int = RRF_K) -> dict[int, float]:
    """Reciprocal rank fusion: cada lista aporta 1/(k + posición). Devuelve {índice: puntuación}."""
    out: dict[int, float] = {}
    for r in rankings:
        for pos, idx in enumerate(r):
            out[idx] = out.get(idx, 0.0) + 1.0 / (k + pos + 1)
    return out


# ── prior de antigüedad e importancia ───────────────────────────────────────
def recency_factor(age_days: float, half_life_days: float = 365.0) -> float:
    """1.0 para lo reciente, baja suavemente hacia 0.85 con los años. Nunca descarta nada."""
    return 0.85 + 0.15 * math.exp(-math.log(2) * max(age_days, 0.0) / half_life_days)


def importance_factor(importance: float | None) -> float:
    """0.9–1.1. La importancia la fija el usuario o el extractor (0,5 = neutra), no la longitud de una respuesta."""
    imp = 0.5 if importance is None else min(max(float(importance), 0.0), 1.0)
    return 0.9 + 0.2 * imp


def parse_ts(s: str | None) -> float | None:
    """'2026-10-19T08:30:00Z' o '2026-10-19' → segundos UTC. None si no se entiende."""
    if not s:
        return None
    for fmt, n in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d", 10)):
        try:
            return float(calendar.timegm(time.strptime(s[:n].replace("T", " "), fmt)))
        except ValueError:
            continue
    return None


# ── expansión temporal de la consulta ───────────────────────────────────────
_DAY = 86400.0
_MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
    "gener": 1, "febrer": 2, "marc": 3, "maig": 5, "juny": 6, "juliol": 7, "agost": 8, "setembre": 9,
    "octubre_ca": 10, "novembre": 11, "desembre": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}
_NUM = {"un": 1, "una": 1, "uno": 1, "dos": 2, "dues": 2, "two": 2, "tres": 3, "three": 3, "cuatro": 4, "quatre": 4,
        "four": 4, "cinco": 5, "cinc": 5, "five": 5}
_UNIT = r"(?P<u>d[ií]as?|dies|days?|semanas?|setmanes?|weeks?|meses|mes(?:os)?|months?|a[ñn]os?|anys?|years?)"
_NUMRE = r"(?P<n>\d+|" + "|".join(_NUM) + r")"


@dataclass(frozen=True)
class TimeRange:
    start: float
    end: float
    phrase: str            # texto de la consulta que se interpretó como tiempo (se quita antes de buscar por palabras)

    def contains(self, ts: float | None) -> bool:
        return ts is not None and self.start <= ts < self.end


def _month_bounds(year: int, month: int) -> tuple[float, float]:
    a = float(calendar.timegm((year, month, 1, 0, 0, 0)))
    y2, m2 = (year + 1, 1) if month == 12 else (year, month + 1)
    return a, float(calendar.timegm((y2, m2, 1, 0, 0, 0)))


def _local(now: float):
    return time.gmtime(now)


def time_range(query: str, now: float | None = None) -> TimeRange | None:
    """Rango de fechas al que se refiere la consulta, o None. Reglas simples es/ca/en, sin LLM."""
    now = time.time() if now is None else now
    q = _plain(query)
    g = _local(now)
    today0 = now - (g.tm_hour * 3600 + g.tm_min * 60 + g.tm_sec)

    def rng(a, b, m):
        return TimeRange(a, b, m.group(0))

    if m := re.search(r"\b(anteayer|abans d'?ahir|day before yesterday)\b", q):
        return rng(today0 - 2 * _DAY, today0 - _DAY, m)
    if m := re.search(r"\b(ayer|ahir|yesterday)\b", q):
        return rng(today0 - _DAY, today0, m)
    if m := re.search(r"\b(hoy|avui|today)\b", q):
        return rng(today0, today0 + _DAY, m)
    if m := re.search(r"\b(fin de semana|cap de setmana|weekend)\s+(pasado|passat|last)\b|\blast weekend\b", q):
        wd = g.tm_wday                               # lunes = 0
        sat = today0 - ((wd - 5) % 7 or 7) * _DAY
        return rng(sat, sat + 2 * _DAY, m)
    if m := re.search(r"\b(semana pasada|setmana passada|last week)\b", q):
        wd = g.tm_wday
        mon_this = today0 - wd * _DAY
        return rng(mon_this - 7 * _DAY, now + _DAY, m)           # semana anterior + lo que va de esta (ambigüedad habitual)
    if m := re.search(r"\b(esta semana|aquesta setmana|this week)\b", q):
        return rng(now - 7 * _DAY, now + 7 * _DAY, m)
    if m := re.search(r"\b(mes pasado|mes passat|last month)\b", q):
        y, mo = g.tm_year, g.tm_mon - 1
        if mo == 0:
            y, mo = y - 1, 12
        a, b = _month_bounds(y, mo)
        return rng(a, b, m)
    if m := re.search(r"\b(este mes|aquest mes|this month)\b", q):
        a, b = _month_bounds(g.tm_year, g.tm_mon)
        return rng(a, b, m)
    if m := re.search(r"\b(ano pasado|any passat|last year)\b", q):
        a, _ = _month_bounds(g.tm_year - 1, 1)
        _, b = _month_bounds(g.tm_year - 1, 12)
        return rng(a, b, m)
    if m := re.search(r"\b(hace unos dias|hace pocos dias|fa uns dies|fa pocs dies|a few days ago)\b", q):
        return rng(now - 7 * _DAY, now - _DAY, m)
    m = (re.search(r"\b(?:hace|fa)\s+" + _NUMRE + r"\s+" + _UNIT + r"\b", q)
         or re.search(r"\b" + _NUMRE + r"\s+" + _UNIT + r"\s+ago\b", q))
    if m:
        n_raw = m.group("n")
        n = int(n_raw) if n_raw.isdigit() else _NUM[n_raw]
        u = m.group("u")
        dias = (1 if u.startswith(("dia", "dies", "day")) else 7 if u.startswith(("sem", "set", "week"))
                else 30 if u.startswith(("mes", "month")) else 365)
        centro = now - n * dias * _DAY
        margen = max(dias * 0.5, 1) * _DAY
        return rng(centro - margen, centro + margen, m)
    # AUD-MEM-09: una fecha concreta («el 12 de octubre», «12 d'octubre», «October 12», «2026-10-12») acota ese DÍA. Antes no
    # se entendía y la pregunta solo podía casar por palabras (el recuerdo no suele llevar la fecha escrita).
    if m := re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", q):
        return _dia(int(m.group(1)), int(m.group(2)), int(m.group(3)), m, now)
    meses = "|".join(sorted({n.split("_")[0] for n in _MESES}, key=len, reverse=True))
    if m := (re.search(r"\b(\d{1,2})\s+(?:de\s+|d')?(" + meses + r")\b(?:\s+(?:de|del)\s+(\d{4}))?", q)
             or re.search(r"\b(" + meses + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(\d{4}))?", q)):
        a, b = (m.group(1), m.group(2)) if m.group(1).isdigit() else (m.group(2), m.group(1))
        mes = _MESES.get(b) or _MESES.get(b + "_ca")
        anio = int(m.group(3)) if m.group(3) else None
        r = _dia(anio, mes, int(a), m, now)
        if r is not None:
            return r
    for nombre, mes in _MESES.items():
        base = nombre.split("_")[0]
        if m := re.search(r"\b(?:en|a|in|durante|d'|mes de|mes d')\s*" + base + r"\b", q):
            y = g.tm_year if mes <= g.tm_mon else g.tm_year - 1
            a, b = _month_bounds(y, mes)
            return rng(a, b, m)
    return None


def _dia(anio, mes, dia, m, now: float) -> "TimeRange | None":
    """Rango de un día (UTC). Sin año: el de este año si ya pasó; si no, el del año anterior."""
    g = _local(now)
    try:
        if anio is None:
            anio = g.tm_year if (mes, dia) <= (g.tm_mon, g.tm_mday) else g.tm_year - 1
        a = float(calendar.timegm((anio, mes, dia, 0, 0, 0)))
        if time.gmtime(a)[:3] != (anio, mes, dia):          # 31 de febrero y similares
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    return TimeRange(a, a + _DAY, m.group(0))


def strip_phrase(query: str, tr: TimeRange | None) -> str:
    """Quita de la consulta la expresión temporal (para no buscar «semana» como contenido)."""
    if tr is None:
        return query
    plain = _plain(query)
    i = plain.find(tr.phrase)
    return query if i < 0 else (query[:i] + " " + query[i + len(tr.phrase):]).strip()


# ── decidir qué hacer con un hecho nuevo ────────────────────────────────────
_UPDATE_HINT = re.compile(
    r"\b(ya no|ahora|ara|he cambiado|cambie|cambio|cambi[oó]|he canviat|canvi[ae]|corregid\w*|corregit|he corregido|"
    r"en realidad|de fet|actualiza\w*|no longer|now|actually|changed|update[ds]?|correction|mud[eé]|em vaig mudar|"
    r"antes .{0,20} ahora|ya\s+(uso|vivo|trabajo)|ja no|mudad\w*|m'he mudat|(me )?he pasado a|he passat a|switched to|moved to)\b",
    re.IGNORECASE)
_HINT_WORDS = frozenset(["ya", "no", "ahora", "ara", "now", "cambie", "cambio", "cambi", "canvia", "canvi", "corregi",
                         "actual", "realid", "longer", "chang"])


def _overlap(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def norm_text(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", _plain(t))).strip()


def decide_op(new_text: str, neighbors: list[dict]) -> tuple[str, str | None]:
    """(operación, id del vecino afectado). Operaciones: 'new' | 'duplicate' | 'update'.

    `neighbors`: [{'id','content'}] los más parecidos (≤ 5). Heurística conservadora: sólo hay 'update' si el texto
    nuevo trae una señal explícita de cambio Y comparte contenido con el vecino. Contradicciones dudosas se dejan
    como 'new' (conviven; la revisión de memoria las muestra) en vez de borrar nada.
    """
    n_norm = norm_text(new_text)
    ts_new = set(content_terms(new_text))
    best: tuple[float, str] | None = None
    for nb in neighbors:
        old_norm = norm_text(nb.get("content", ""))
        if old_norm == n_norm:
            return "duplicate", nb["id"]
        ts_old = set(content_terms(nb.get("content", "")))
        sim = len(ts_new & ts_old) / max(len(ts_new | ts_old), 1)
        if sim >= 0.9:
            from app.memory.consolidate import has_negation
            if has_negation(new_text) != has_negation(nb.get("content", "")):
                return "update", nb["id"]          # «prefiero NO hablar en inglés» contradice a «prefiero hablar en inglés»: la sustituye
            return "duplicate", nb["id"]
    # AUD-MEM-01: la señal se busca en el texto SIN tildes. Antes «Cambié a Linux» (la forma habitual, con tilde) no casaba
    # con `cambie`/`cambi[oó]` y el dato viejo («Uso Windows») seguía vigente junto al nuevo.
    if _UPDATE_HINT.search(_plain(new_text or "")):
        for nb in neighbors:
            ts_old = set(content_terms(nb.get("content", "")))
            ov = _overlap(ts_new - _HINT_WORDS, ts_old)
            if ov >= 0.25 and (best is None or ov > best[0]):
                best = (ov, nb["id"])
    if best:
        return "update", best[1]
    return "new", None


# ── AUD-MEM-03: «olvida que…» — qué datos menciona la orden ─────────────────
# Antes el almacén borraba todo recuerdo que contuviera CUALQUIER palabra de más de 3 letras de la orden («olvida que me gusta
# el color azul» borraba también «Me gusta el Audi TT» y «Me gusta el ajedrez») y el perfil, cualquier palabra de ≥ 3 letras
# («color» se llevaba «Mi color favorito es el rojo»). Ahora un dato se olvida si contiene al menos 2/3 de las raíces con
# contenido de la orden (todas si son 1 o 2), sin contar el verbo de la orden ni los de gusto o intensidad.
_FORGET_STOP = frozenset(stem(fold(w)) for w in """
olvida olvides olvidar olvidate forget oblida oblidis vergiss oublie memoria memory memòria recuerdo recuerda
gusta gustan gustaba encanta encantan agrada agraden like likes love loves mucho muchísimo muy bastante molt really very
también tambien també also too lo de eso esto aixo això
""".split())


def forget_terms(texto: str) -> set[str]:
    return {t for t in content_terms(texto) if t not in _FORGET_STOP}


def mentions(objetivo: str | set[str], frase: str) -> bool:
    """¿`frase` es uno de los datos a los que se refiere la orden de olvidar `objetivo`?"""
    q = objetivo if isinstance(objetivo, set) else forget_terms(objetivo)
    if not q:
        return False
    comunes = len(q & set(content_terms(frase)))
    return comunes >= (len(q) if len(q) <= 2 else math.ceil(len(q) * 2 / 3))


# ── Olvido con sustitución (decisión de Pau, 30-nov) ─────────────────────────
# «olvida que vivía en Lyon» casaba (AUD-MEM-03) con «Ya no vivo en Lyon, ahora vivo en Bolonia» y lo borraba entero: se perdía
# el dato VIGENTE. Ahora, si el recuerdo trae una sustitución (las mismas señales que AUD-MEM-01) y se puede partir con seguridad
# en «lo antiguo» y «lo vigente», se reescribe quedándose solo con lo vigente («Vivo en Bolonia»), sin mencionar lo olvidado.
# Si no se puede separar con seguridad (todo en una cláusula, partes no contiguas, lo vigente también menciona lo olvidado…),
# `vigente_tras_olvido` devuelve None y quien llama lo borra como antes.
_CLAUSULAS = re.compile(
    r"[.;!?\n]+|,|\s+(?=(?:pero|però|but|sino|mientras que|whereas)\b)"
    r"|\s+(?:y|i|and)\s+(?=(?:ahora|ara|now|ya no|ja no|no longer|actualmente|actualment|currently)\b)",
    re.IGNORECASE)
_ANTIGUO = re.compile(r"\b(ya no|ja no|no longer|anymore|any more|antes|abans|before|previously|formerly|anteriorment\w*|"
                      r"used to|solia|sol[ií]a|ya no)\b")
_NUEVO = re.compile(r"\b(ahora|ara|now|actualmente|actualment|currently|(me )?he pasado a|(m')?he passat a|m'he passat a|"
                    r"cambie a|he cambiado a|he canviat a|vaig canviar a|switched to|moved to|me he mudado|me mude|m'he mudat|"
                    r"em vaig mudar|desde hace poco|recently)\b")
_CONECTOR_INICIAL = re.compile(r"^(?:\s|,)*(?:(?:y|(?-i:i)|and|pero|però|but|sino que|sino|ahora mismo|ahora|ara mateix|ara|now|"
                               r"actualmente|actualment|currently|en cambio|en canvi|instead)\b[\s,:]*)+", re.IGNORECASE)


def _clausulas(texto: str) -> list[tuple[int, int, str]]:
    out, ini = [], 0
    for m in _CLAUSULAS.finditer(texto):
        if m.start() > ini:
            out.append((ini, m.start(), texto[ini:m.start()]))
        ini = m.end()
    if ini < len(texto):
        out.append((ini, len(texto), texto[ini:]))
    return [c for c in out if c[2].strip()]


def vigente_tras_olvido(objetivo: str | set[str], frase: str) -> str | None:
    """Lo que queda VIGENTE de `frase` al olvidar `objetivo`, o None si hay que borrarla entera (o no se puede separar).

    «Ya no vivo en Lyon, ahora vivo en Bolonia» − «vivía en Lyon» → «Vivo en Bolonia». Solo reescribe si: la frase trae una
    señal de sustitución; al menos una cláusula menciona lo olvidado y se descarta; lo que queda es contiguo, tiene contenido,
    no menciona lo olvidado ni es a su vez «antiguo» (ya no / antes…); y hay una marca de vigencia (ahora / me he pasado a…)
    en lo que queda o de antigüedad en lo descartado."""
    q = objetivo if isinstance(objetivo, set) else forget_terms(objetivo)
    texto = frase or ""
    if not q or not _UPDATE_HINT.search(_plain(texto)):
        return None
    cls = _clausulas(texto)
    if len(cls) < 2:
        return None
    quedan, menciona_viejo, marca = [], False, False
    for i, (_a, _b, t) in enumerate(cls):
        p = _plain(t)
        antiguo = bool(_ANTIGUO.search(p))
        if mentions(q, t):
            menciona_viejo = True
            marca = marca or antiguo
            continue
        if antiguo:                       # otra parte antigua («ya no uso X»): tampoco es vigente
            continue
        if not (set(content_terms(t)) - _HINT_WORDS):
            continue                      # cláusula sin contenido («ahora», «en realidad»)
        quedan.append(i)
        marca = marca or bool(_NUEVO.search(p))
    if not (menciona_viejo and quedan and marca) or quedan != list(range(quedan[0], quedan[-1] + 1)):
        return None
    nuevo = texto[cls[quedan[0]][0]:cls[quedan[-1]][1]]
    nuevo = _CONECTOR_INICIAL.sub("", nuevo).strip(" ,;:.-—")
    if not nuevo or mentions(q, nuevo) or not (set(content_terms(nuevo)) - _HINT_WORDS):
        return None
    return nuevo[0].upper() + nuevo[1:]
