"""core/prefix_telemetry.py — telemetría de la caché de prefijo y detector de rupturas (P44).

Ollama reutiliza el cálculo del prompt por PREFIJO EXACTO. Aquí se parte el prompt en segmentos con nombre, se calcula un
hash estable de cada uno y, por conversación, se registra el primer segmento que cambió ('primer_corte'). Una ruptura en
`herramientas` o `sistema` sin un cambio legítimo (conector activado, skill cambiada) es evitable y se avisa con el diff.
Con prompt_eval_count se estima cuánto se reutilizó. Métricas: andromeda_prefix_reuse_ratio (histograma) y
andromeda_prefix_break_total{segmento}. El detalle por petición solo con ANDROMEDA_DIAGNOSTICS=1.
"""
from __future__ import annotations

import difflib
import hashlib
import re
import os
import threading
from collections import Counter, OrderedDict

ORDEN = ("herramientas", "sistema", "skill", "instrucciones_proyecto", "historial", "memoria", "rag", "web", "mensaje")
EVITABLES = {"herramientas", "sistema"}
_VOLATIL = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?\b|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_LOCK = threading.Lock()
_ULTIMO: OrderedDict[str, dict] = OrderedDict()           # conversación → {segmento: (hash, texto)}
_BREAKS: Counter = Counter()
_RATIOS: list[float] = []
BUCKETS = (0.1, 0.25, 0.5, 0.75, 0.9, 1.0)
MAX_CONV = 200
# AND-47: versión explícita del prompt estático. Subirla (o cambiar la política que lo condiciona) invalida el prefijo a propósito:
# la ruptura se cuenta como «version» y NO es evitable. Una versión sin cambio de contenido nunca debe cambiar.
PROMPT_VERSION = "1"
_BREAKS_TOOLSET: Counter = Counter()                      # AND-84: rupturas declaradas del conjunto de herramientas, por motivo
_CACHE: Counter = Counter()                               # AND-47: cached / uncached / unknown
_VKEY = "__version__"
CACHED_MIN_RATIO = 0.25                                   # ≥ → cached; ≤ UNCACHED_MAX_RATIO → uncached; en medio → unknown
UNCACHED_MAX_RATIO = 0.05


def version_tag(policy: str = "") -> str:
    """Etiqueta de versión del prefijo estático: versión del prompt (+ override por entorno) y huella de política."""
    return f"{os.environ.get('ANDROMEDA_PROMPT_VERSION') or PROMPT_VERSION}:{policy or '-'}"


def invalidate(conv_key: str | None = None) -> int:
    """Invalidación explícita: olvida la referencia de una conversación (o todas). La siguiente petición no cuenta como ruptura."""
    with _LOCK:
        if conv_key is None:
            n = len(_ULTIMO)
            _ULTIMO.clear()
            return n
        return 1 if _ULTIMO.pop(conv_key, None) is not None else 0


def record_toolset_break(reason: str) -> None:
    with _LOCK:
        _BREAKS_TOOLSET[str(reason)] += 1


def cache_status(estimated_prompt_tokens: int | None, prompt_eval_count: int | None, *,
                 count_excludes_cached: bool | None = None) -> str:
    """Tri-valor honesto. En Ollama `prompt_eval_count` puede contar TODO el prompt (también lo reutilizado): salvo que quien
    llama haya verificado que solo cuenta lo evaluado (`count_excludes_cached=True`), el dato no es fiable → «unknown».
    Nunca se infiere «cached» de un dato ausente o ambiguo."""
    estado = "unknown"
    if count_excludes_cached is True and estimated_prompt_tokens and prompt_eval_count:
        r = (estimated_prompt_tokens - prompt_eval_count) / estimated_prompt_tokens
        estado = "cached" if r >= CACHED_MIN_RATIO else "uncached" if r <= UNCACHED_MAX_RATIO else "unknown"
    with _LOCK:
        _CACHE[estado] += 1
    return estado


def _norm(t: str) -> str:
    return re.sub(r"[ \t]+", " ", (t or "").strip())


def segment_hash(text: str) -> str:
    return hashlib.sha256(_norm(text).encode("utf-8")).hexdigest()[:16]


def volatile_in(text: str) -> list[str]:
    """Campos volátiles (fechas con hora, uuids) que romperían la caché si están en el prefijo."""
    return [m.group(0) for m in _VOLATIL.finditer(text or "")]


def exact_hash(text: str) -> str:
    """AD4 BE-04: huella BYTE A BYTE (solo se recortan los extremos, como hace `PromptParts.render`). `segment_hash` colapsa los
    espacios internos, así que un cambio de espaciado en el prefijo pasaba como «sin corte» aunque la caché KV (coincidencia
    exacta de tokens) sí se rompe."""
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()[:16]


def segments(parts: dict[str, str], est=None) -> list[dict]:
    est = est or (lambda t: int(len(t) / 3.2) + (1 if t else 0))
    return [{"segmento": n, "hash": segment_hash(parts.get(n, "")), "exact": exact_hash(parts.get(n, "")), "tokens": est(parts.get(n, "") or "")}
            for n in ORDEN if parts.get(n)]


def observe(conv_key: str, parts: dict[str, str], *, legit_changes: set[str] | None = None, est=None,
            version: str | None = None) -> dict:
    """Registra la petición y devuelve {segmentos, primer_corte, evitable, diff}.
    `version` (AND-47): si cambia respecto a la petición anterior de la conversación, el corte es «version» (invalidación
    explícita, no evitable) y se ignora el diff por segmento."""
    segs = segments(parts, est)
    actual = {s["segmento"]: (s["hash"], parts.get(s["segmento"], "")) for s in segs}
    if version is not None:
        actual[_VKEY] = (version, "")
    with _LOCK:
        prev = _ULTIMO.get(conv_key)
        _ULTIMO[conv_key] = actual
        _ULTIMO.move_to_end(conv_key)
        while len(_ULTIMO) > MAX_CONV:
            _ULTIMO.popitem(last=False)
    corte, diff = None, ""
    if prev is not None and version is not None and _VKEY in prev and prev[_VKEY][0] != version:
        corte = "version"
        with _LOCK:
            _BREAKS[corte] += 1
        return {"segmentos": segs, "primer_corte": corte, "evitable": False, "diff": ""}
    if prev is not None:
        for n in ORDEN:
            if n == "mensaje":
                break
            pa, ac = prev.get(n) or ("", ""), actual.get(n) or ("", "")
            if pa[0] != ac[0] or (pa[1] or "").strip() != (ac[1] or "").strip():      # AD4 BE-04: también cambios solo de espaciado
                corte = n
                diff = "\n".join(list(difflib.unified_diff((prev.get(n) or ("", ""))[1].splitlines(),
                                                           (actual.get(n) or ("", ""))[1].splitlines(), lineterm="", n=0))[:40])
                break
    evitable = bool(corte in EVITABLES and corte not in (legit_changes or set()))
    if corte:
        with _LOCK:
            _BREAKS[corte] += 1
    return {"segmentos": segs, "primer_corte": corte, "evitable": evitable, "diff": diff if evitable else ""}


def reuse_ratio(estimated_prompt_tokens: int, prompt_eval_count: int | None) -> float | None:
    """Tokens reutilizados ≈ estimados − evaluados (mínimo 0). None si Ollama no informó."""
    if not prompt_eval_count or not estimated_prompt_tokens:
        return None
    r = max(0.0, (estimated_prompt_tokens - prompt_eval_count) / estimated_prompt_tokens)
    with _LOCK:
        _RATIOS.append(r)
        del _RATIOS[:-5000]
    return round(r, 3)


def prometheus_lines() -> list[str]:
    with _LOCK:
        L = ["# TYPE andromeda_prefix_reuse_ratio histogram"]
        for b in BUCKETS:
            L.append(f'andromeda_prefix_reuse_ratio_bucket{{le="{b}"}} {sum(1 for r in _RATIOS if r <= b)}')
        L += [f'andromeda_prefix_reuse_ratio_bucket{{le="+Inf"}} {len(_RATIOS)}', f"andromeda_prefix_reuse_ratio_count {len(_RATIOS)}",
              f"andromeda_prefix_reuse_ratio_sum {round(sum(_RATIOS), 3)}", "# TYPE andromeda_prefix_break_total counter"]
        L += [f'andromeda_prefix_break_total{{segmento="{s}"}} {n}' for s, n in sorted(_BREAKS.items())]
        L += ["# TYPE andromeda_toolset_break_total counter"]
        L += [f'andromeda_toolset_break_total{{motivo="{s}"}} {n}' for s, n in sorted(_BREAKS_TOOLSET.items())]
        L += ["# TYPE andromeda_prefix_cache_total counter"]
        L += [f'andromeda_prefix_cache_total{{estado="{e}"}} {_CACHE.get(e, 0)}' for e in ("cached", "uncached", "unknown")]
    return L


# ── AD4 BE-04: normalización y prueba de estabilidad del prefijo estático ─────────────────────────────────────────────────────
# Elementos que rompían (o podían romper) el prefijo: espaciado interno del sistema (antes no se detectaba), orden de las
# herramientas (depende del orden de registro), orden de claves de los argumentos de tool_calls al reserializar el historial,
# y fecha con HORA o uuid en el sistema (`volatile_in`). La fecha sola cambia como mucho una vez al día y es legítima.
# La normalización toca lo que ve el modelo (solo el orden): OPCIONAL, ANDROMEDA_PREFIX_NORMALIZE=1, apagada por defecto.
import json as _json


def normalize_enabled() -> bool:
    return os.environ.get("ANDROMEDA_PREFIX_NORMALIZE", "0").strip().lower() in ("1", "true", "yes", "on")


def canonical_json(obj) -> str:
    return _json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sort_keys(v):
    if isinstance(v, dict):
        return {k: _sort_keys(v[k]) for k in sorted(v)}
    if isinstance(v, list):
        return [_sort_keys(x) for x in v]
    return v


def normalize_request(messages: list[dict], opts: dict) -> tuple[list[dict], dict]:
    """Copia normalizada (no muta lo recibido): herramientas por nombre y claves de `tool_calls` ordenadas. El contenido no cambia."""
    msgs = []
    for m in messages:
        tcs = m.get("tool_calls") if isinstance(m, dict) else None
        if isinstance(tcs, list) and tcs:
            m = {**m, "tool_calls": [_sort_keys(tc) for tc in tcs]}
        msgs.append(m)
    o = dict(opts)
    tools = o.get("tools")
    if isinstance(tools, list) and all(isinstance(t, dict) for t in tools):
        o["tools"] = sorted(tools, key=lambda t: str((t.get("function") or {}).get("name") or t.get("name") or ""))
    return msgs, o


def first_byte_diff(a: str, b: str) -> int | None:
    """Índice (bytes UTF-8) del primer byte distinto; None si son idénticos."""
    x, y = a.encode("utf-8"), b.encode("utf-8")
    for i in range(min(len(x), len(y))):
        if x[i] != y[i]:
            return i
    return None if len(x) == len(y) else min(len(x), len(y))


def check_stability(turns: list[dict[str, str]], static: tuple[str, ...] = ("herramientas", "sistema", "skill"),
                    allowed: dict[int, set[str]] | None = None) -> dict:
    """Compara byte a byte la parte estática de cada turno con la anterior. `allowed[i]` = segmentos con cambio legítimo en el turno i."""
    for i in range(1, len(turns)):
        for seg in static:
            if seg in (allowed or {}).get(i, set()):
                continue
            off = first_byte_diff((turns[i - 1].get(seg) or "").strip(), (turns[i].get(seg) or "").strip())
            if off is not None:
                return {"stable": False, "turns": len(turns), "first_break": {"turn": i, "segment": seg, "offset": off}}
    return {"stable": True, "turns": len(turns), "first_break": None}
