"""code/session_tools.py — CODE-09: lo que el menú de sesión hace en el servidor (redacción y transcripción).

Bifurcar y exportar una sesión copian conversación: antes de salir de la sesión original se enmascaran claves, tokens, correos y rutas con
el nombre de usuario (mismo detector que «compartir», `share/redact.py`). La entrada nunca se muta.
La transcripción tiene tres vistas: `normal` (solo texto), `reasoning` (añade el razonamiento SOLO si el modelo lo expuso) y `detailed`
(añade además las herramientas usadas).
"""
from __future__ import annotations

import re
from typing import Any

from app.security.redact import mask_all

VIEWS = ("normal", "reasoning", "detailed")
MAX_MESSAGES = 2000


def normalize_view(view: Any) -> str:
    return view if view in VIEWS else "normal"


def redact_value(v: Any) -> tuple[Any, int]:
    """Copia de `v` con cada texto enmascarado; devuelve (copia, nº de textos que cambiaron)."""
    if isinstance(v, str):
        out = mask_all(v)
        return out, int(out != v)
    if isinstance(v, list):
        res, n = [], 0
        for x in v:
            y, k = redact_value(x)
            res.append(y)
            n += k
        return res, n
    if isinstance(v, dict):
        res, n = {}, 0
        for k_, x in v.items():
            y, k = redact_value(x)
            res[k_] = y
            n += k
        return res, n
    return v, 0


def redact_messages(messages: list[dict]) -> tuple[list[dict], int]:
    out, n = redact_value(messages)
    return out, n


def _slug(title: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", (title or "sesion")).strip("-.")[:60]
    return s or "sesion"


def transcript(title: str, messages: list[dict], view: str = "normal") -> dict:
    view = normalize_view(view)
    msgs, n = redact_messages(messages)
    head, _ = redact_value(str(title or ""))
    lines = [f"# {head or 'Sesión'}", ""]
    for m in msgs:
        role = "Usuario" if m.get("role") == "user" else "Asistente"
        lines += [f"## {role}", "", str(m.get("content") or "").strip(), ""]
        meta = m.get("metadata") if isinstance(m.get("metadata"), dict) else {}
        if view in ("reasoning", "detailed") and meta.get("thinking"):
            lines += ["> Razonamiento (el modelo lo expuso):", ">", *[f"> {ln}" for ln in str(meta["thinking"]).splitlines()], ""]
        if view == "detailed" and isinstance(meta.get("agent_steps"), list):
            lines.append("Herramientas usadas:")
            for s in meta["agent_steps"]:
                if isinstance(s, dict):
                    lines.append(f"- `{s.get('name', '?')}` {'✓' if s.get('ok') else '✗'} {str(s.get('args') or '')[:200]} → {str(s.get('result') or '')[:200]}")
            lines.append("")
    return {"markdown": "\n".join(lines).rstrip() + "\n", "redacted": n, "view": view, "filename": f"{_slug(head)}.md"}
