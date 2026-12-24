"""
tool_select.py — Selector ÚNICO de herramientas por mensaje (Fase 13 · H2).

Sustituye la coincidencia de palabras de `select_tools` por una puntuación ponderada al estilo de Claude Code
(coincidencia exacta de parte del nombre > subcadena > `search_hint` > descripción) más BM25 (`ToolIndex`) como desempate.
Las reglas fijas (escritura fuera, web solo con URL, hora → tiempo, servidores excluidos) viven en `config/tool_routing.yaml`.

Garantías: lista vacía si nada supera el umbral (= responder sin herramientas); nunca se ofrecen herramientas de escritura;
sin PyYAML o con el archivo roto se usan los mismos valores embebidos (falla hacia lo seguro, no hacia lo abierto).
La segunda señal con embeddings (`nomic-embed-text`) del prompt NO está implementada: queda desactivada.
"""
from __future__ import annotations

from app.platform_support.fastyaml import safe_load
from app.platform_support.paths import bundle_config
import re
from functools import lru_cache
from pathlib import Path

from app.core.bm25 import fold

_DEFAULTS: dict = {
    "write_tools": ["write_file", "edit_file", "create_directory", "move_file", "append_file", "delete_file", "make_dir", "create_file"],
    "excluded_servers": ["builtin-fs"],
    "web_tool_hints": ["fetch", "navigate", "scrape", "browse", "puppeteer", "screenshot", "click"],
    "url_regex": r"https?://", "url_bonus": 6,
    "time_rule": {"pattern": r"\b(hora|time|zona horaria|timezone|uhr|heure|hora actual)\b", "tool_contains": "time", "bonus": 6},
    "always_load": [],
    "weights": {"name_exact": 12, "name_substring": 6, "search_hint": 4, "description": 2, "bm25": 1.0},
    "stopwords": ["the", "and", "for", "with", "that", "this", "from", "into", "your", "you", "que", "para", "con", "por", "los", "las",
                  "una", "uno", "del", "como", "esta", "este", "quiero", "puedes", "favor", "dame", "hazme", "tool", "tools", "use",
                  "using", "file", "files", "returns", "given", "then", "when", "what", "which", "busca", "buscar", "lista", "listar", "muestra", "mostrar", "dime", "cual", "cuando", "donde", "sobre",
                  "desde", "hasta", "entre", "tiene", "hace", "hacer", "algo", "todo", "toda", "todos", "todas"],
    "min_score": 5.0, "min_score_short": 2.5, "short_terms": 4,
    "k_by_size": {"small": 4, "mid": 6, "large": 8},
    "size_bands_b": {"small": 9.5, "mid": 16.5},
}

ROUTING_PATH = bundle_config() / "tool_routing.yaml"


@lru_cache(maxsize=4)
def _load(path: str) -> dict:
    cfg = dict(_DEFAULTS)
    try:
        data = safe_load(Path(path).read_text(encoding="utf-8")) or {}
        if isinstance(data, dict):
            for k, v in data.items():
                if k in _DEFAULTS and isinstance(v, type(_DEFAULTS[k])):
                    cfg[k] = v
    except Exception:                                          # noqa: BLE001 — archivo ausente o roto: valores embebidos
        pass
    return cfg


def load_routing(path: str | Path | None = None) -> dict:
    return _load(str(path or ROUTING_PATH))


def _split(text: str) -> list[str]:
    t = re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "")
    return [w for w in re.findall(r"[a-z0-9]+", fold(t).replace("_", " ")) if len(w) >= 2]


def _stem(w: str) -> str:
    """Quita plurales/terminaciones sencillas (es/en): «correos»→«correo», «issues»→«issue»; no toca palabras cortas."""
    if len(w) > 4 and w.endswith("es"):
        return w[:-2] if w[:-2].endswith(("c", "d", "l", "n", "r", "z", "x")) else w[:-1]
    if len(w) > 3 and w.endswith("s"):
        return w[:-1]
    return w


def query_terms(prompt: str, cfg: dict) -> list[str]:
    stop = set(cfg["stopwords"])
    out = []
    for w in _split(prompt):
        if len(w) < 3 or w in stop:
            continue
        s = _stem(w)
        if s not in out:
            out.append(s)
    return out


def _hint(t) -> str:
    h = getattr(t, "search_hint", "") or ""
    ann = getattr(t, "annotations", None) or {}
    return str(h or (ann.get("searchHint") if isinstance(ann, dict) else "") or "")


def size_band(params_b: float | None, cfg: dict) -> str:
    if not params_b or params_b <= 0:
        return "small"                                          # desconocido → el más conservador
    b = cfg["size_bands_b"]
    return "small" if params_b <= b["small"] else "mid" if params_b <= b["mid"] else "large"


def catalog_version(tools) -> str:
    """POST-HAR-03: versión del catálogo ofrecido (nombre+descripción+esquema de cada herramienta, sin depender del orden).
    Sirve para atribuir una medición del selector a un catálogo concreto; NO es una autorización."""
    import hashlib
    import json
    h = hashlib.sha256()
    for part in sorted(json.dumps([getattr(t, "server_id", ""), getattr(t, "name", ""), getattr(t, "description", "") or "",
                                   getattr(t, "input_schema", None) or {}], sort_keys=True, default=str) for t in tools or []):
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


# AME-019: la lista de NOMBRES de escritura no basta (un servidor externo llama `save_note` o `sync` a lo que modifica archivos).
# «Escritura» aquí = modifica archivos o carpetas (lo que Andromeda hace con sus bloques ```andromeda:write```); otras herramientas
# con efectos (correo, calendario…) siguen ofreciéndose y pasan por los permisos de ejecución. Se clasifica por PROPIEDADES.
_WRITE_VERBS = frozenset({"write", "edit", "create", "delete", "remove", "move", "rename", "append", "update", "patch", "put", "save",
                          "overwrite", "truncate", "copy", "mkdir", "make", "touch", "replace", "insert", "upload", "store", "sync", "apply"})
_FILE_NOUNS = frozenset({"file", "files", "dir", "directory", "directories", "folder", "folders", "path", "note", "notes", "document",
                         "doc", "workspace", "fs", "disk"})
_READ_TOKENS = frozenset({"get", "list", "read", "search", "find", "query", "show", "describe", "lookup", "view", "count", "check",
                          "status", "stat", "info", "tree", "head", "tail", "grep", "ls", "cat", "inspect", "fetch", "browse"})
_PATH_ARGS = frozenset({"path", "paths", "file", "filename", "file_name", "filepath", "file_path", "dest", "destination", "directory",
                        "dir", "folder", "target_path", "source_path", "output_path"})
_CONTENT_ARGS = frozenset({"content", "contents", "old_string", "new_string", "overwrite", "patch", "diff", "text_to_write", "data"})


def writes_files(t, cfg: dict | None = None) -> bool:
    """¿Puede modificar archivos o carpetas? Por propiedades (anotaciones, verbos del nombre, argumentos del esquema), no solo por
    nombre. Lo desconocido con un argumento de ruta y sin prueba de solo lectura (ni `readOnlyHint` ni verbo de lectura) cuenta
    como escritura posible. Es un filtro de OFERTA al modelo: los permisos de ejecución siguen en core/permissions."""
    cfg = cfg or _DEFAULTS
    name = getattr(t, "name", "") or ""
    if name in cfg["write_tools"]:
        return True
    if cfg.get("write_by_properties") is False:               # quien ya desactivó la política (poda por relevancia) no la recupera por propiedades
        return False
    ann = getattr(t, "annotations", None) or {}
    ann = ann if isinstance(ann, dict) else {}
    sch = getattr(t, "input_schema", None) or {}
    props = {str(k).lower() for k in (sch.get("properties") or {})} if isinstance(sch, dict) and isinstance(sch.get("properties"), dict) else set()
    toks = set(_split(name))
    ruta = bool(props & _PATH_ARGS)
    if ann.get("destructiveHint") is True or ann.get("readOnlyHint") is False:
        return ruta or bool(toks & _FILE_NOUNS)
    if toks & _WRITE_VERBS and (ruta or toks & _FILE_NOUNS):
        return True
    if ruta and props & _CONTENT_ARGS:
        return True
    if ruta and ann.get("readOnlyHint") is not True and not toks & _READ_TOKENS:
        return True                                            # desconocida con ruta: efectos posibles
    return False


def eligible(tools, prompt: str, cfg: dict) -> list:
    """Aplica las reglas fijas de política: escritura (por propiedades) y servidores excluidos fuera; web solo con URL."""
    p = (prompt or "").lower()
    has_url = bool(re.search(cfg["url_regex"], p))
    out = []
    for t in tools or []:
        name = getattr(t, "name", "") or ""
        if writes_files(t, cfg) or getattr(t, "server_id", "") in cfg["excluded_servers"]:
            continue
        if any(x in name.lower() for x in cfg["web_tool_hints"]) and not has_url:
            continue
        out.append(t)
    return out


def rank(tools, prompt: str, cfg: dict | None = None) -> list[tuple[float, object]]:
    """[(puntuación, herramienta)] de mayor a menor, SOLO las que tienen alguna señal. Respeta las reglas fijas."""
    cfg = cfg or load_routing()
    from app.mcp.tool_budget import ToolIndex
    cands = eligible(tools, prompt, cfg)
    q = query_terms(prompt, cfg)
    if not cands or not q:
        return []
    w = cfg["weights"]
    p = (prompt or "").lower()
    has_url = bool(re.search(cfg["url_regex"], p))
    time_hit = bool(re.search(cfg["time_rule"]["pattern"], p))
    bm = {r["name"]: r["score"] for r in ToolIndex(cands).search(prompt, k=20)}      # tokens sin recortar: los de la descripción tampoco lo están
    scored = []
    for t in cands:
        name = getattr(t, "name", "") or ""
        parts = [_stem(x) for x in _split(name)]
        hint = {_stem(x) for x in _split(_hint(t))}
        desc = {_stem(x) for x in _split(getattr(t, "description", "") or "")}
        s = 0.0
        for term in q:
            if term in parts:
                s += w["name_exact"]
            elif len(term) >= 4 and any(x.startswith(term) or (len(x) >= 4 and term.startswith(x)) for x in parts):
                s += w["name_substring"]
            if term in hint:
                s += w["search_hint"]
            if term in desc:
                s += w["description"]
        s += bm.get(name, 0.0) * w["bm25"] if s > 0 else 0.0
        if has_url and any(x in name.lower() for x in cfg["web_tool_hints"]):
            s += cfg["url_bonus"]
        if time_hit and cfg["time_rule"]["tool_contains"] in name.lower():
            s += cfg["time_rule"]["bonus"]
        if s > 0:
            scored.append((round(s, 3), t))
    scored.sort(key=lambda x: (-x[0], getattr(x[1], "name", "")))
    return scored


def select(tools, prompt: str, k: int | None = None, *, params_b: float | None = None, cfg: dict | None = None) -> list:
    """Herramientas a ofrecer para este mensaje (lista vacía = ninguna). `k` por defecto según el tamaño del modelo."""
    cfg = cfg or load_routing()
    k = k if k is not None else cfg["k_by_size"][size_band(params_b, cfg)]
    umbral = cfg["min_score_short"] if len(query_terms(prompt, cfg)) <= cfg["short_terms"] else cfg["min_score"]
    ranked = rank(tools, prompt, cfg)
    chosen = [t for s, t in ranked if s >= umbral][:k]
    # Regla de URL: si el mensaje trae una URL, al menos una herramienta web entra SIEMPRE (con catálogos grandes el BM25 de otras
    # herramientas con «lee…» la dejaba fuera: hallazgo del banco con 100 herramientas de relleno).
    if re.search(cfg["url_regex"], (prompt or "").lower()):
        hints = cfg["web_tool_hints"]          # el orden de la lista es la prioridad (fetch antes que navegar, antes que clic)
        webs = [(min(i for i, h in enumerate(hints) if h in getattr(t, "name", "").lower()), -s, t) for s, t in ranked
                if any(h in getattr(t, "name", "").lower() for h in hints)]
        web = [t for _i, _s, t in sorted(webs, key=lambda x: (x[0], x[1], getattr(x[2], "name", "")))][:2]
        web = web[:max(0, k)]                                  # AME-019: la regla de URL tampoco supera K
        falta = [t for t in web if t not in chosen]
        if falta:
            chosen = [t for t in chosen if t not in web][: max(0, k - len(web))]
            chosen = [*web, *chosen]
    # always_load: nunca contra las reglas de política (escritura, servidores excluidos, web sin URL) y DENTRO de K. Si no caben,
    # desplazan a las de menor puntuación; las que entran por la regla de URL no se desplazan.
    fijas = [t for t in eligible(tools, prompt, cfg) if getattr(t, "name", "") in cfg["always_load"]
             and getattr(t, "name", "") not in {getattr(c, "name", "") for c in chosen}][:max(0, k)]
    if fijas:
        protegidas = [t for t in chosen if any(h in getattr(t, "name", "").lower() for h in cfg["web_tool_hints"])] \
            if re.search(cfg["url_regex"], (prompt or "").lower()) else []
        hueco = max(0, k - len(protegidas) - len(fijas))
        resto = [t for t in chosen if t not in protegidas][:hueco]
        chosen = [*protegidas, *resto, *fijas][:k]
    return chosen
