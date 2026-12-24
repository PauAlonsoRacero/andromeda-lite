"""mcp/tool_budget.py — medidor de tokens de herramientas, presupuesto por tamaño de modelo y búsqueda local (maestro 1.2 §10.2 D).

Cuello de botella con modelos locales: el coste de las definiciones y descubrir la herramienta, no elegirla. Por eso:
· `measure` estima los tokens de lo que se enviaría al modelo (≈4 caracteres/token: una ESTIMACIÓN, no el tokenizador real);
· `assess` compara con un presupuesto por tamaño de modelo y con el 15 % de `num_ctx`;
· `ToolIndex` es una búsqueda BM25 sobre nombre + descripción que hace el CLIENTE (no el modelo), para servidores con muchas herramientas.

LOS UMBRALES (7–9B ≤10 herramientas/2 500 tokens; 12–16B ≤15; 20–27B ≤25/5 000; siempre ≤15 % de num_ctx) son una INFERENCIA de la
investigación, NO medidos: se pueden cambiar con `Thresholds`. La detección de `tools` se hace con /api/show (`capabilities`).
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass

from app.core.bm25 import fold, idf as _idf, term_score

CTX_FRACTION = 0.15


@dataclass(frozen=True)
class Thresholds:
    max_tools: int
    max_tokens: int


# (tamaño máximo en miles de millones de parámetros, umbral). Desconocido → el más conservador.
_BANDS = [(9.5, Thresholds(10, 2500)), (16.5, Thresholds(15, 3500)), (1e9, Thresholds(25, 5000))]


def thresholds_for(params_b: float | None) -> Thresholds:
    if not params_b or params_b <= 0:
        return _BANDS[0][1]
    for top, th in _BANDS:
        if params_b <= top:
            return th
    return _BANDS[-1][1]


def est_tokens(text: str) -> int:
    return (len(text) + 3) // 4


def _tool_fields(t) -> tuple[str, str, dict]:
    if isinstance(t, dict):
        return str(t.get("name", "")), str(t.get("description", "")), t.get("input_schema") or t.get("inputSchema") or t.get("parameters") or {}
    return str(getattr(t, "name", "")), str(getattr(t, "description", "")), getattr(t, "input_schema", None) or {}


def measure(tools) -> dict:
    """Tokens estimados de cada herramienta tal como se enviaría (nombre + descripción + esquema)."""
    per = {}
    for t in tools:
        name, desc, schema = _tool_fields(t)
        per[name] = est_tokens(name + desc + json.dumps(schema, ensure_ascii=False, separators=(",", ":")))
    return {"count": len(per), "tokens": sum(per.values()), "per_tool": per}


def parse_params_b(model: str) -> float | None:
    """Tamaño en B de parámetros a partir del nombre (`qwen3:8b`, `gemma3:27b-it-q4`, `granite:350m`). None si no se sabe."""
    m = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)\s*([bm])\b", (model or "").lower().replace("-", " ").replace(":", " "))
    if not m:
        return None
    v = float(m.group(1))
    return v / 1000 if m.group(2) == "m" else v


def assess(tools, *, num_ctx: int | None, params_b: float | None = None, has_tools_capability: bool | None = None) -> dict:
    m = measure(tools)
    th = thresholds_for(params_b)
    ctx_cap = int(num_ctx * CTX_FRACTION) if num_ctx else None
    tok_cap = min(th.max_tokens, ctx_cap) if ctx_cap else th.max_tokens
    reasons = []
    if has_tools_capability is False:
        reasons.append("no_tools_capability")
    if m["count"] > th.max_tools:
        reasons.append("too_many_tools")
    if m["tokens"] > tok_cap:
        reasons.append("too_many_tokens")
    return {"count": m["count"], "tokens": m["tokens"], "per_tool": m["per_tool"],
            "pct_ctx": round(100 * m["tokens"] / num_ctx, 1) if num_ctx else None,
            "budget_tools": th.max_tools, "budget_tokens": tok_cap, "params_b": params_b,
            "params_known": params_b is not None, "reasons": reasons,
            "disable_connectors": has_tools_capability is False,          # sin `tools` en /api/show: no se ofrecen
            "suggest_search": any(r in reasons for r in ("too_many_tools", "too_many_tokens")),
            "estimate": True}


def _norm(text: str) -> list[str]:
    t = fold(text)
    t = re.sub(r"([a-z])([A-Z])", r"\1 \2", t)
    return [w for w in re.findall(r"[a-z0-9]+", t.replace("_", " ")) if len(w) >= 2]


class ToolIndex:
    """BM25 (Okapi) sobre nombre + descripción. Se reconstruye entero: son decenas o cientos de herramientas."""
    K1, B = 1.5, 0.75

    def __init__(self, tools) -> None:
        self.docs: list[tuple[str, str, Counter, int]] = []
        for t in tools:
            name, desc, _ = _tool_fields(t)
            toks = _norm(name.replace("_", " ")) * 2 + _norm(desc)              # el nombre pesa el doble
            self.docs.append((name, desc, Counter(toks), len(toks)))
        n = len(self.docs) or 1
        self.avg = sum(d[3] for d in self.docs) / n
        df: Counter = Counter()
        for d in self.docs:
            df.update(d[2].keys())
        self.idf = {w: _idf(n, c) for w, c in df.items()}

    def search(self, query: str, k: int = 5) -> list[dict]:
        q = _norm(query)
        if not q or not self.docs:
            return []
        out = []
        for name, desc, tf, ln in self.docs:
            s = 0.0
            for w in q:
                s += term_score(self.idf.get(w, 0), tf.get(w, 0), ln, self.avg, self.K1, self.B)
            if s > 0:
                out.append({"name": name, "description": desc[:200], "score": round(s, 3)})
        out.sort(key=lambda r: (-r["score"], r["name"]))
        return out[:max(1, min(int(k), 20))]
