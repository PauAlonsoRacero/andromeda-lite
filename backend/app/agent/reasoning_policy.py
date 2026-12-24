"""reasoning_policy.py — AND-198 (Maestro 12): política de reenvío del razonamiento previo.

`apply_reasoning_policy(messages, policy)`: «none» (por defecto en modelos locales: no se reenvía; se devuelve aparte para trazas),
«last» (solo el del último mensaje del asistente) o «all». Con `native_blocks_required=True` (proveedor que exige sus bloques
nativos, AND-48) no se toca nada. Quita el campo `thinking`/`reasoning` y los bloques <think>…</think> del `content`.
No muta la entrada. NO validado con modelos reales (ver PROGRESS).
"""
from __future__ import annotations

import re

POLICIES = ("none", "last", "all")
DEFAULT_LOCAL = "none"
_THINK = re.compile(r"<(think|thinking)>.*?</\1>\s*", re.S)
_KEYS = ("thinking", "reasoning", "reasoning_content")


def apply_reasoning_policy(messages: list[dict], policy: str = DEFAULT_LOCAL, *, native_blocks_required: bool = False
                           ) -> tuple[list[dict], list[dict]]:
    """→ (mensajes a enviar, trazas retiradas [{index, text}])."""
    if native_blocks_required:
        return list(messages), []
    if policy not in POLICIES:
        policy = DEFAULT_LOCAL
    asis = [i for i, m in enumerate(messages) if m.get("role") == "assistant"]
    keep = set() if policy == "none" else ({asis[-1]} if policy == "last" and asis else set(asis) if policy == "all" else set())
    out, traces = [], []
    for i, m in enumerate(messages):
        if m.get("role") != "assistant" or i in keep:
            out.append(m)
            continue
        n = {k: v for k, v in m.items() if k not in _KEYS}
        txt = [str(m[k]) for k in _KEYS if m.get(k)]
        c = n.get("content")
        if isinstance(c, str) and _THINK.search(c):
            txt += [x.group(0) for x in _THINK.finditer(c)]
            n["content"] = _THINK.sub("", c)
        if txt:
            traces.append({"index": i, "text": "\n".join(txt)})
        out.append(n)
    return out, traces
