"""core/budget.py — presupuesto de tokens por petición y «cascada de tokens» (P47).

Porcentajes de num_ctx por bloque (config/budget.yaml; punto de partida de la Parte IV §4.C — HIPÓTESIS a medir). Lo que
un bloque no usa pasa, por prioridad, a historial y RAG. El recorte es por secciones (párrafos/líneas), nunca a mitad de
frase. El ratio caracteres/token se calibra por modelo y tipo (prosa/código/JSON) con prompt_eval_count (media móvil).
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path


from app.platform_support.fastyaml import safe_load
from app.platform_support.paths import bundle_config

RAIZ = bundle_config().parent
DEFAULT_PCT = {"respuesta": 0.18, "sistema": 0.04, "skill": 0.05, "memoria": 0.05, "rag": 0.10, "web": 0.10,
               "herramientas": 0.10, "historial": 0.24}
REDISTRIBUIR_A = ("historial", "rag")
EXTERNOS = {"rag", "web", "herramientas"}
_RATIO = {"prosa": 3.2, "codigo": 2.6, "json": 2.4}
_CAL: dict[tuple[str, str], tuple[float, int]] = {}
_LOCK = threading.RLock()
_METRICS = {"tokens": {}, "saturation": 0.0, "truncations": 0}


def kind_of(text: str) -> str:
    t = text or ""
    if t.lstrip().startswith(("{", "[")) and t.count(":") > 2:
        return "json"
    if "```" in t or re.search(r"\bdef |\bclass |;\s*$|=>|\{\s*$", t, re.M):
        return "codigo"
    return "prosa"


def ratio(model: str, kind: str) -> float:
    with _LOCK:
        return _CAL.get((model, kind), (_RATIO[kind], 0))[0]


def calibrate(model: str, text: str, prompt_eval_count: int) -> float:
    """Actualiza el ratio con un dato real (media móvil, como mucho 50 muestras de memoria)."""
    k = kind_of(text)
    if not prompt_eval_count or not text:
        return ratio(model, k)
    r = len(text) / prompt_eval_count
    with _LOCK:
        prev, n = _CAL.get((model, k), (_RATIO[k], 0))
        nuevo = (prev * n + r) / (n + 1)
        _CAL[(model, k)] = (nuevo, min(n + 1, 50))
    return nuevo


def estimate(text: str, model: str = "") -> int:
    return int(len(text or "") / ratio(model, kind_of(text))) + (1 if text else 0)


def trim_sections(text: str, max_tokens: int, model: str = "") -> str:
    """Recorta por secciones (párrafos; si uno solo no cabe, por líneas). Nunca corta una frase por la mitad."""
    if estimate(text, model) <= max_tokens:
        return text
    trozos = re.split(r"(\n\s*\n)", text)
    out = ""
    for t in trozos:
        if estimate(out + t, model) > max_tokens:
            break
        out += t
    if not out.strip():
        for linea in text.splitlines(keepends=True):
            if estimate(out + linea, model) > max_tokens:
                break
            out += linea
    if not out.strip():                         # una sola línea enorme: cortar en el último fin de frase (o palabra)
        corte = text[: int(max_tokens * ratio(model, kind_of(text)))]
        fin = max(corte.rfind(". "), corte.rfind(".\n"), corte.rfind("? "), corte.rfind("! "))
        out = corte[: fin + 1] if fin > len(corte) // 2 else corte[: corte.rfind(" ")] if " " in corte else corte
    with _LOCK:
        _METRICS["truncations"] += 1
    return out.rstrip() + "\n[… recortado por presupuesto de contexto]"


# PERF: budget.yaml se parseaba en cada mensaje (ContextBudget lo usa como default_factory). Caché por (ruta, mtime, tamaño):
# un cambio en el archivo se ve en la petición siguiente. Se devuelve siempre un dict nuevo (los valores son números).
_PCT_CACHE: dict[str, tuple[tuple[int, int], dict]] = {}


def load_pct(path: Path | None = None) -> dict:
    try:
        p = path or RAIZ / "config" / "budget.yaml"
        st = Path(p).stat()
        firma = (st.st_mtime_ns, st.st_size)
        hit = _PCT_CACHE.get(str(p))
        if hit is None or hit[0] != firma:
            d = safe_load(Path(p).read_text(encoding="utf-8")) or {}
            hit = (firma, {**DEFAULT_PCT, **(d.get("porcentajes") or {})})
            _PCT_CACHE[str(p)] = hit
        return dict(hit[1])
    except (OSError, ValueError):
        return dict(DEFAULT_PCT)


@dataclass
class ContextBudget:
    num_ctx: int
    model: str = ""
    pct: dict = field(default_factory=load_pct)
    num_predict: int | None = None

    def caps(self, usados: dict[str, int]) -> dict[str, int]:
        """Tope por bloque, con lo no usado redistribuido a historial y RAG."""
        resp = self.num_predict if self.num_predict else int(self.num_ctx * self.pct["respuesta"])
        base = {b: int(self.num_ctx * p) for b, p in self.pct.items() if b != "respuesta"}
        sobra = sum(max(0, base[b] - usados.get(b, 0)) for b in base if b not in REDISTRIBUIR_A)
        for b in REDISTRIBUIR_A:
            extra = sobra // len(REDISTRIBUIR_A)
            base[b] += extra
        base["respuesta"] = resp
        return base

    def apply(self, bloques: dict[str, str]) -> tuple[dict[str, str], dict]:
        """Recorta los bloques que se pasan de su tope y devuelve la cascada para la interfaz."""
        usados = {b: estimate(t, self.model) for b, t in bloques.items()}
        topes = self.caps(usados)
        out = {}
        for b, t in bloques.items():
            tope = topes.get(b)
            out[b] = trim_sections(t, tope, self.model) if tope is not None and usados[b] > tope else t
        total = sum(estimate(t, self.model) for t in out.values()) + topes["respuesta"]
        sat = round(total / self.num_ctx, 3) if self.num_ctx else 0.0
        por_bloque = {b: estimate(t, self.model) for b, t in out.items()}
        with _LOCK:
            _METRICS["tokens"] = por_bloque
            _METRICS["saturation"] = sat
        cascada = {"num_ctx": self.num_ctx, "saturacion": sat, "aviso": sat > 0.85, "editar_contexto": sat > 0.9,
                   "bloques": [{"bloque": b, "usado": estimate(out[b], self.model), "presupuesto": topes.get(b),
                                "recortado": out[b] != bloques[b], "externo": b in EXTERNOS} for b in bloques]}
        return out, cascada


def prometheus_lines() -> list[str]:
    with _LOCK:
        L = ["# TYPE andromeda_context_tokens gauge"]
        L += [f'andromeda_context_tokens{{bloque="{b}"}} {n}' for b, n in sorted(_METRICS["tokens"].items())]
        L += ["# TYPE andromeda_context_saturation gauge", f"andromeda_context_saturation {_METRICS['saturation']}",
              "# TYPE andromeda_truncation_total counter", f"andromeda_truncation_total {_METRICS['truncations']}"]
    return L
