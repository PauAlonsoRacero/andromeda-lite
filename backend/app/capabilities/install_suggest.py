"""install_suggest.py — 15-dic: el orquestador detecta que a la tarea le vendría bien algo que NO está activo (un plugin apagado,
un conector MCP del catálogo sin instalar o una skill que solo se lanza con «/nombre») y lo PROPONE en una ventana emergente.

Reglas (invariantes del proyecto):
  · Solo propone. Nada se instala ni se activa sin que la persona pulse el botón; un MCP sigue el flujo de revisión del catálogo
    (token de lo revisado + perfil de aislamiento) y entra DESACTIVADO. Activar un plugin es reversible (Ajustes → Plugins).
  · Local: los candidatos salen de lo que ya hay en el equipo (plugins de config/, copias guardadas del catálogo MCP, skills
    cargadas). Detectar no descarga nada ni llama a ningún servicio; tampoco usa el modelo.
  · El texto del catálogo es de terceros: se recorta, se muestra como dato y nunca puntúa por encima de un nombre exacto.
  · Sin contenido del usuario en disco: el almacén guarda solo ids («no volver a sugerir»), nunca el mensaje. En incógnito, nada.
  · Poco ruido: como mucho UNA propuesta por turno, DOS por conversación, nunca la misma dos veces en una conversación, y nunca
    si lo instalado ya cubre la petición tan bien como el candidato. `ANDROMEDA_SUGGEST_INSTALL=0` lo apaga; la persona también
    («No volver a sugerir nada»).

Señales («actividad»): palabras del mensaje que coinciden con el candidato (raíces, sin palabras genéricas), mención EXACTA de su
nombre («GitHub», «Notion») y, en modo agente, los dominios a los que la tarea intentó llegar con herramientas web (si el agente
fue a api.github.com, el conector de GitHub encaja) o herramientas que el modelo pidió y no existen.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

FILE = "install_suggestions.json"
MAX_PER_CONV = 2
MIN_SCORE = 3                 # una mención exacta del nombre (3) o tres palabras propias del candidato
MARGIN = 2                    # el candidato debe superar a lo ya instalado por este margen
NAME_BONUS = 3
HOST_BONUS = 3
MAX_DESC = 240
KINDS = ("plugin", "mcp", "skill")
# nombres de producto que también son palabras corrientes: no cuentan como «mención exacta»
_NOMBRES_GENERICOS = frozenset("""
data code docs document documents design files file search web browser tools tool server servers plugin plugins skill skills
mail email chat notes note tasks task calendar sheets slides forms drive cloud agent agents test tests review security analytics
productividad documentos datos diseno codigo ventas legal finanzas marketing producto operaciones formacion ingenieria creador
""".split())
_WORD = re.compile(r"[a-z0-9]+")
_AVISO_LICENCIA = "licencia no declarada"         # el directorio integrado no declara licencias: se muestra, no se oculta


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_SUGGEST_INSTALL", "1") != "0"


@dataclass
class Candidate:
    kind: str                         # plugin | mcp | skill
    ref: str                          # id del plugin, «fuente::id» del catálogo MCP o id de la skill
    name: str
    description: str = ""
    keywords: str = ""                # texto extra que puntúa (skills del plugin, categoría, editor)
    names: tuple[str, ...] = ()       # nombres propios que cuentan como mención exacta
    domains: tuple[str, ...] = ()
    needs_keys: tuple[str, ...] = ()
    network: str = ""                 # none | allowlist | open | ""
    origin: str = ""
    warning: str = ""

    @property
    def id(self) -> str:
        return f"{self.kind}:{self.ref}"


@dataclass
class Suggestion:
    id: str
    kind: str
    ref: str
    name: str
    description: str
    action: str                       # enable | review | use
    score: int
    why: dict = field(default_factory=dict)
    needs_keys: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    network: str = ""
    origin: str = ""
    warning: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


# ── texto ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def _norm(text: str) -> list[str]:
    from app.rag.bm25 import _normalize
    from app.skills.loader import _STOPWORDS
    return [w for w in _normalize(text or "") if w not in _STOPWORDS and len(w) >= 3]


def _stems(text: str) -> set[str]:
    from app.skills.loader import _stem
    return {_stem(w) for w in _norm(text)}


@lru_cache(maxsize=2048)
def _catalog_stems(text: str) -> frozenset[str]:
    """Raíces de un texto del CATÁLOGO, que casi nunca cambia entre turnos. Lo que escribe la persona no pasa por aquí: no se retiene."""
    return frozenset(_stems(text))


def _clean(text: str, n: int = MAX_DESC) -> str:
    t = re.sub("[\\x00-\\x1f\\x7f\\u200b-\\u200f\\u202a-\\u202e\\u2066-\\u2069]", " ", str(text or ""))
    t = " ".join(t.split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _name_tokens(*names: str) -> tuple[str, ...]:
    import unicodedata
    out = []
    for n in names:
        t = "".join(c for c in unicodedata.normalize("NFKD", str(n or "").lower()) if not unicodedata.combining(c))
        for w in _WORD.findall(t):
            if len(w) >= 4 and w not in _NOMBRES_GENERICOS and not w.isdigit() and w not in out:
                out.append(w)
    return tuple(out)


# ── candidatos (todo local) ───────────────────────────────────────────────────────────────────────────────────────
def _skill_desc(plugin_dir: str, skill: str) -> str:
    path = os.path.join(str(plugin_dir), "skills", skill, "SKILL.md")
    try:
        st = os.stat(path)
        return _read_desc(path, st.st_mtime_ns, st.st_size)
    except OSError:
        return ""


@lru_cache(maxsize=1024)
def _read_desc(path: str, _mtime: int, _size: int) -> str:
    """Se vuelve a leer solo si el archivo cambia."""
    with open(path, encoding="utf-8", errors="replace") as f:
        head = f.read(3000)
    m = re.search(r"^description:\s*[\"']?(.+?)[\"']?\s*$", head, flags=re.M)
    return m.group(1) if m else ""


def plugin_candidates(plugins_dir: Path, data_dir: Path) -> list[Candidate]:
    """Plugins presentes en el equipo y APAGADOS (o sin activar nunca), salvo los que están en cuarentena."""
    from app import plugins as pl
    try:
        cat = pl.catalog(Path(plugins_dir), pl.user_plugins_dir(Path(data_dir)))
        st = pl.load_state(Path(data_dir))
    except Exception:                                   # noqa: BLE001 — sin catálogo: sin candidatos de plugin
        return []
    out = []
    for p in pl.offered(cat, st):
        if pl.is_enabled(p, st) or _quarantined(p):
            continue
        skills = list(p.get("skills") or [])[:20]
        extra = " ".join([p.get("category") or "", " ".join(p.get("keywords") or []), " ".join(skills),
                          " ".join(_skill_desc(p.get("dir", ""), s) for s in skills[:12])])
        nombres = (p.get("name") or "", p["id"]) if p.get("format") == "claude" else ()
        out.append(Candidate("plugin", p["id"], _clean(p.get("name") or p["id"], 80), _clean(p.get("description")), extra,
                             _name_tokens(*nombres), (), (), "", p.get("origin") or p.get("format") or ""))
    return out


def _quarantined(p: dict) -> bool:
    try:
        path = os.path.join(str(p["dir"]), ".claude-plugin", "andromeda.json")
        st = os.stat(path)
        return _read_quarantine(path, st.st_mtime_ns, st.st_size)
    except (OSError, ValueError, KeyError):
        return False


@lru_cache(maxsize=1024)
def _read_quarantine(path: str, _mtime: int, _size: int) -> bool:
    return bool(json.loads(Path(path).read_text(encoding="utf-8")).get("quarantine"))


def mcp_candidates(entries: list[dict] | None = None, installed: set[str] | None = None) -> list[Candidate]:
    """Entradas de las copias guardadas del catálogo MCP (nunca descarga) que no están instaladas. Fuera: homónimos y avisos."""
    try:
        from app.control_plane import mcp_catalog as catalog
        es = catalog.entries() if entries is None else entries
        inst = set(catalog._installed()) if installed is None else set(installed)
        sid_for = catalog.sid_for
    except Exception:                                   # noqa: BLE001
        return []
    out = []
    for e in es:
        try:
            avisos = [w for w in e.get("warnings") or [] if w != _AVISO_LICENCIA]
            net = (e.get("network") or {})
            if sid_for(e) in inst or e.get("lookalike_of") or avisos or net.get("mode") == "open":
                continue
            out.append(Candidate("mcp", f"{e['source']}::{e['id']}", _clean(e.get("name") or e["id"], 80), _clean(e.get("description")),
                                 str(e.get("display_publisher") or e.get("publisher") or ""),
                                 _name_tokens(e.get("name") or "", e["id"].split("/", 1)[-1]),
                                 tuple(str(d).lower().lstrip("*.") for d in (net.get("domains") or [])),
                                 tuple(e.get("requires_key") or ()), str(net.get("mode") or ""), str(e.get("source") or ""),
                                 _AVISO_LICENCIA if _AVISO_LICENCIA in (e.get("warnings") or []) else ""))
        except (KeyError, TypeError, AttributeError):
            continue
    return out


def skill_candidates(registry) -> list[Candidate]:
    """Skills cargadas que el modelo NO puede lanzar (pendientes de gate, comandos, con efectos): se proponen como «/nombre»."""
    if registry is None:
        return []
    from app.skills import policy
    out = []
    for sk in list(getattr(registry, "skills", {}).values()):
        try:
            if policy.model_may_invoke(sk) or not policy.user_may_invoke(sk):
                continue
            out.append(Candidate("skill", sk.id, sk.name, _clean(sk.description), str(sk.triggers or ""), (), (), (), "", sk.plugin or "local"))
        except Exception:                               # noqa: BLE001
            continue
    return out


# ── señales de actividad (agente) ─────────────────────────────────────────────────────────────────────────────────
_URL = re.compile(r"https?://[^\s\"'<>]+", re.I)


def activity_from_events(events: list[dict]) -> dict:
    """Solo metadatos: hosts a los que intentaron llegar las herramientas y nombres de herramientas pedidas que no existen."""
    hosts, missing = [], []
    for e in events or []:
        if e.get("type") != "tool":
            continue
        args = e.get("args") if isinstance(e.get("args"), dict) else {}
        for v in args.values():
            for u in _URL.findall(v) if isinstance(v, str) else []:
                h = (urlparse(u).hostname or "").lower()
                if h and h not in hosts:
                    hosts.append(h)
        res = str(e.get("result") or "")
        if not e.get("ok") and ("no existe" in res or "desconocida" in res or "unknown tool" in res.lower()):
            n = str(e.get("name") or "")
            if n and n not in missing:
                missing.append(n)
    return {"hosts": hosts[:20], "missing_tools": missing[:10]}


def _base(host: str) -> str:
    """Dominio «registrable» aproximado (dos últimas etiquetas; tres si la penúltima es corta, como co.uk). Solo para SUGERIR."""
    p = [x for x in str(host or "").lower().split(".") if x]
    n = 3 if len(p) >= 3 and len(p[-2]) <= 3 and len(p[-1]) == 2 else 2
    return ".".join(p[-n:])


def _host_match(hosts, domains) -> str:
    for h in hosts or ():
        for d in domains or ():
            if d and (h == d or h.endswith("." + d) or _base(h) == _base(d)):
                return h
    return ""


# ── decisión ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _generic_stems(cands: list[Candidate]) -> frozenset[str]:
    cuenta: dict[str, int] = {}
    for c in cands:
        for w in _catalog_stems(f"{c.name} {c.description}"):
            cuenta[w] = cuenta.get(w, 0) + 1
    umbral = max(4, len(cands) // 10)
    return frozenset(w for w, n in cuenta.items() if n >= umbral)


def _query_terms(query: str):
    """Una vez por consulta. Las instrucciones genéricas no identifican un plugin."""
    import unicodedata
    q = "".join(ch for ch in unicodedata.normalize("NFKD", (query or "").lower()) if not unicodedata.combining(ch))
    palabras = set(_WORD.findall(q))
    return palabras, _stems(query)


def score(query: str, c: Candidate, *, generic: frozenset[str] = frozenset(), hosts=(), missing_tools=()) -> tuple[int, dict]:
    return _score(*_query_terms(query), c, generic, hosts, missing_tools)


def _score(palabras, qs, c, generic, hosts, missing_tools):
    # Los nombres son menciones exactas. La raíz de «contexto» también es la de Context7.
    propias = sorted({w for w in qs & _catalog_stems(f"{c.name} {c.description} {c.keywords}") if w not in generic})
    nombre = next((n for n in c.names if n in palabras), "")
    host = _host_match(hosts, c.domains)
    falta = next((t for t in missing_tools or () if any(n in t.lower() for n in c.names)), "")
    s = len(propias) + (NAME_BONUS if nombre else 0) + (HOST_BONUS if host else 0) + (NAME_BONUS if falta else 0)
    why = {"terms": propias[:6]}
    if nombre:
        why["named"] = nombre
    if host:
        why["host"] = host
    if falta:
        why["missing_tool"] = falta
    return s, why


def detect(query: str, cands: list[Candidate], *, installed_best: int = 0, hosts=(), missing_tools=(), skip: set[str] = frozenset(),
           limit: int = 1) -> list[Suggestion]:
    """Mejores candidatos que superan el umbral Y a lo ya instalado por `MARGIN`. Empates entre dos tipos: gana el más ligero
    (skill < plugin < MCP), porque necesita menos permisos."""
    if not (query or "").strip() and not hosts:
        return []
    terms = _query_terms(query)
    generic = _generic_stems(cands) | _stems("solo plan cambios explica leer ejemplo only explain changes read example")
    peso = {"skill": 0, "plugin": 1, "mcp": 2}
    res = []
    for c in cands:
        if c.id in skip:
            continue
        s, why = _score(*terms, c, generic, hosts, missing_tools)
        if s >= MIN_SCORE and s >= installed_best + MARGIN:
            res.append((s, c, why))
    res.sort(key=lambda t: (-t[0], peso.get(t[1].kind, 9), t[1].name.lower()))
    out = []
    for s, c, why in res[:max(1, limit)]:
        if len(res) > 1 and res[1][0] == s and res[1][1].kind == c.kind and not (why.get("named") or why.get("host")):
            break                                         # empate sin nombre ni dominio: no se adivina
        out.append(Suggestion(c.id, c.kind, c.ref, c.name, c.description, {"plugin": "enable", "mcp": "review", "skill": "use"}[c.kind],
                              s, why, list(c.needs_keys), list(c.domains), c.network, c.origin, c.warning))
    return out


# ── almacén: «no volver a sugerir» y recuento por conversación ────────────────────────────────────────────────────
class SuggestStore:
    """`<datos>/install_suggestions.json`: {"off": bool, "never": [ids]}. Los recuentos por conversación viven en memoria.
    Sin ruta (incógnito): todo en memoria y nada se escribe."""

    _MEM: dict[str, dict] = {}
    _LOCK = threading.RLock()

    def __init__(self, data_dir: str | Path | None):
        self.file = Path(data_dir) / FILE if data_dir else None

    def _load(self) -> dict:
        if self.file is None:
            return {"off": False, "never": []}
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        if not isinstance(d, dict):
            d = {}
        return {"off": bool(d.get("off")), "never": [str(x) for x in d.get("never") or [] if isinstance(x, str)][:500]}

    def _save(self, d: dict) -> None:
        if self.file is None:
            return
        from app.platform_support.fsutil import atomic_write_text
        self.file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.file, json.dumps(d, ensure_ascii=False, indent=1))

    def settings(self) -> dict:
        d = self._load()
        return {"enabled": enabled() and not d["off"], "off": d["off"], "never": d["never"]}

    def set_off(self, off: bool) -> None:
        with self._LOCK:
            d = self._load()
            d["off"] = bool(off)
            self._save(d)

    def forget_never(self, sid: str | None = None) -> None:
        with self._LOCK:
            d = self._load()
            d["never"] = [] if sid is None else [x for x in d["never"] if x != sid]
            self._save(d)

    def _conv(self, conv: str) -> dict:
        c = self._MEM.setdefault(str(conv or "agent"), {"shown": [], "ts": time.time()})
        if len(self._MEM) > 500:                          # tope de memoria: fuera la más antigua
            self._MEM.pop(min(self._MEM, key=lambda k: self._MEM[k]["ts"]))
        return c

    def skip_for(self, conv: str) -> set[str]:
        with self._LOCK:
            return set(self._load()["never"]) | set(self._conv(conv)["shown"])

    def may_suggest(self, conv: str) -> bool:
        with self._LOCK:
            return enabled() and not self._load()["off"] and len(self._conv(conv)["shown"]) < MAX_PER_CONV

    def shown(self, conv: str, sid: str) -> None:
        with self._LOCK:
            c = self._conv(conv)
            if sid not in c["shown"]:
                c["shown"].append(sid)
            c["ts"] = time.time()

    def answer(self, conv: str, sid: str, choice: str) -> None:
        """choice: accept | later | never. «never» se recuerda en disco (solo el id); «later» solo en esta conversación."""
        if choice not in ("accept", "later", "never"):
            raise ValueError("respuesta no válida (accept, later o never)")
        if not re.fullmatch(r"(plugin|mcp|skill):[\w.:/@-]{1,200}", str(sid)):
            raise ValueError("identificador no válido")
        self.shown(conv, sid)
        if choice == "never":
            with self._LOCK:
                d = self._load()
                if sid not in d["never"]:
                    d["never"].append(sid)
                self._save(d)


def reset_memory() -> None:
    """Para tests: olvida los recuentos por conversación."""
    with SuggestStore._LOCK:
        SuggestStore._MEM.clear()


# ── punto de entrada común (agente y chat) ────────────────────────────────────────────────────────────────────────
def installed_best_for(query: str, registry) -> int:
    """Lo bien que YA encaja lo instalado: el solapamiento de la mejor skill que el router activaría (0 si ninguna)."""
    if registry is None or not (query or "").strip():
        return 0
    try:
        from app.skills.router import explain
        hits = registry.match(query, k=1)
        return explain(hits[0], query)[0] if hits else 0
    except Exception:                                   # noqa: BLE001
        return 0


def suggest_for_turn(*, query: str, conv: str, data_dir: Path, plugins_dir: Path | None, registry=None, events: list[dict] | None = None,
                     incognito: bool = False, kinds=KINDS, mcp_connected: set[str] = frozenset()) -> Suggestion | None:
    """Una propuesta o None. Nunca lanza: una sugerencia jamás rompe el turno."""
    try:
        store = SuggestStore(None if incognito else data_dir)
        if not store.may_suggest(conv):
            return None
        act = activity_from_events(events or [])
        cands: list[Candidate] = []
        if "skill" in kinds:
            cands += skill_candidates(registry)
        if "plugin" in kinds and plugins_dir is not None:
            cands += plugin_candidates(plugins_dir, data_dir)
        if "mcp" in kinds:
            cands += [c for c in mcp_candidates() if not (set(c.names) & {str(x).lower() for x in mcp_connected})]
        best = installed_best_for(query, registry)
        res = detect(query, cands, installed_best=best, hosts=act["hosts"], missing_tools=act["missing_tools"], skip=store.skip_for(conv))
        if not res:
            return None
        store.shown(conv, res[0].id)
        return res[0]
    except Exception:                                   # noqa: BLE001
        return None


# ── harness: conectores que espera un plugin y no están conectados ─────────────────────────────────────────────────
def missing_connectors(registry, skill_ids, plugins_dir: Path | None, data_dir: Path | None, connected: set[str]) -> dict[str, list[str]]:
    """{skill_id: [conectores del plugin de la skill sin servidor MCP conectado con ese nombre]}. Solo nombres del manifiesto local."""
    if registry is None or plugins_dir is None:
        return {}
    from app import plugins as pl
    try:
        cat = {p["id"]: p for p in pl.catalog(Path(plugins_dir), pl.user_plugins_dir(Path(data_dir)) if data_dir else None)}
    except Exception:                                   # noqa: BLE001
        return {}
    con = {str(x).lower() for x in connected}
    out: dict[str, list[str]] = {}
    for sid in skill_ids:
        sk = registry.get(sid)
        p = cat.get(getattr(sk, "plugin", "") or "") if sk is not None else None
        if not p:
            continue
        faltan = [c for c in [*(p.get("connectors") or []), *(p.get("blocked_connectors") or [])] if not any(str(c).lower() in s for s in con)]
        if faltan:
            out[sid] = faltan[:5]
    return out


def connectors_hint(missing: dict[str, list[str]]) -> str:
    if not missing:
        return ""
    partes = [f"«{sid}» suele usar {', '.join(c)}" for sid, c in missing.items()]
    return ("Conectores no disponibles en este equipo: " + "; ".join(partes) + ". No inventes datos de esos servicios: trabaja con "
            "lo que tengas (archivos, texto del usuario) y, si de verdad hacen falta, dile al usuario que puede añadirlos en Conectores.")
