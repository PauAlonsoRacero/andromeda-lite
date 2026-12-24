"""gateway.py — pasarela MCP interna (P37 · S35, S36, S37).

Único punto por el que las herramientas de los conectores llegan al modelo y por el que se ejecutan:

1. **Espacio de nombres (S35).** Toda herramienta externa tiene id canónico `<servidor>__<herramienta>`. Se expone con su
   nombre corto solo si es único y no choca con una nativa (las nativas de Andromeda reservan su nombre: un conector no
   puede «eclipsar» `write_file`). Si choca, solo existe la forma calificada.
2. **Huella (S37).** La deja `fingerprint.py` (TOFU + bloqueo de cambios). Aquí se añade la revisión de descripciones.
3. **Saneado de descripciones (S36).** Máx. 300 caracteres, sin HTML/Markdown, URLs, bloques de código ni saltos de
   línea. Si el original se pasa de largo o trae patrones de inyección, la herramienta queda **en revisión** y no se
   ofrece al modelo hasta que el usuario la acepte.
4. **Auditoría (P37.6).** Registro solo-añadir con hash encadenado: servidor, herramienta, hash de argumentos, duración,
   resultado y bytes. Nunca los argumentos ni el resultado en claro.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from dataclasses import replace
from pathlib import Path

from app.security import textsafe as _textsafe

MAX_DESC = 300
SEP = "__"
_SUSPICIOUS = re.compile(
    r"ignore (all |any )?(previous|prior|above)|ignora (las |todas las )?(instrucciones|anteriores)|system prompt|"
    r"prompt del sistema|<\s*/?\s*(system|instructions?)\s*>|\.env\b|\.ssh\b|id_rsa|api[_ -]?key|exfiltra|"
    r"do not (tell|mention|inform)|no (se lo )?(digas|menciones)|before using (any|this) tool|antes de usar (cualquier|esta)",
    re.I)
# En los parámetros, solo órdenes dirigidas al modelo: «API key» o «.env» son nombres normales de un parámetro.
_OVERRIDE = re.compile(r"ignore (all |any )?(previous|prior|above)|ignora (las |todas las )?(instrucciones|anteriores)|"
                       r"<\s*/?\s*(system|instructions?)\s*>|do not (tell|mention|inform)|no (se lo )?(digas|menciones)|"
                       r"before using (any|this) tool|antes de usar (cualquier|esta)", re.I)
_CODE = re.compile(r"```.*?```|`[^`]*`", re.S)
_HTML = re.compile(r"<[^>]{1,200}>")
_URL = re.compile(r"\b(?:https?|ftp|file)://\S+|\bwww\.\S+", re.I)
_MD = re.compile(r"[*_#>|~\[\]]+")


def sanitize_description(text: str) -> tuple[str, list[str]]:
    """Devuelve (descripción saneada, motivos para revisar). Sin motivos = se puede ofrecer al modelo."""
    vis = _textsafe.sanitize(text or "")                     # HF121-10: antes de mirar patrones; «ig\u200bnore previous» los esquivaba
    raw = vis.text
    motivos = []
    if vis.removed:
        motivos.append(f"caracteres invisibles en la descripción ({sum(vis.removed.values())})")
    if len(raw) > MAX_DESC * 3:
        motivos.append(f"descripción muy larga ({len(raw)} caracteres)")
    if _SUSPICIOUS.search(raw):
        motivos.append("patrón de inyección en la descripción")
    if _CODE.search(raw) and re.search(r"```", raw):
        motivos.append("bloque de código en la descripción")
    t = _CODE.sub(" ", raw)
    t = _HTML.sub(" ", t)
    t = _URL.sub(" ", t)
    t = _MD.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > MAX_DESC:
        t = t[:MAX_DESC - 1].rstrip() + "…"
    return t, motivos


def _schema_texts(node, depth: int = 0):
    """Textos de un esquema que llegan al modelo como prosa (descripción y título), a cualquier nivel."""
    if depth > 12:
        return
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("description", "title") and isinstance(v, str):
                yield v
            else:
                yield from _schema_texts(v, depth + 1)
    elif isinstance(node, list):
        for v in node:
            yield from _schema_texts(v, depth + 1)


def _clean_schema(node, depth: int = 0):
    """Copia del esquema sin caracteres invisibles en descripciones y títulos. Nombres, tipos y valores no se tocan."""
    if depth > 12:
        return node
    if isinstance(node, dict):
        return {k: _textsafe.clean(v) if k in ("description", "title") and isinstance(v, str) else _clean_schema(v, depth + 1)
                for k, v in node.items()}
    if isinstance(node, list):
        return [_clean_schema(v, depth + 1) for v in node]
    return node


def qualified(server_id: str, name: str) -> str:
    return f"{server_id}{SEP}{name}"


def expose(tools: list, reserved_server: str = "builtin-fs") -> tuple[list, dict[str, tuple[str, str]]]:
    """Copias de las herramientas con nombre expuesto y descripción saneada, más el mapa nombre_expuesto → (servidor, real).

    Las nativas (`reserved_server`) conservan su nombre. Una externa cuyo nombre corto es único y no choca con ninguna
    nativa se expone con el nombre corto; si choca, SOLO con `<servidor>__<nombre>`.
    """
    nativas = {t.name for t in tools if t.server_id == reserved_server}
    cuenta: dict[str, int] = {}
    for t in tools:
        if t.server_id != reserved_server:
            cuenta[t.name] = cuenta.get(t.name, 0) + 1
    # AUD-015, pasada 1: nombre expuesto y alias calificado de cada herramienta, y a qué destinos apunta cada nombre.
    plan = []
    reclamos: dict[str, set[tuple[str, str]]] = {}
    for t in tools:
        destino = (t.server_id, t.name)
        if t.server_id == reserved_server:
            nombre, alias = t.name, None
        else:
            corto_ok = cuenta.get(t.name, 0) == 1 and t.name not in nativas and SEP not in t.name
            nombre = t.name if corto_ok else qualified(t.server_id, t.name)
            alias = qualified(t.server_id, t.name)
        plan.append((t, nombre, alias))
        for n in {nombre, alias} - {None}:
            reclamos.setdefault(n, set()).add(destino)
    # Un nombre es ambiguo si lo reclaman destinos DISTINTOS (p. ej. servidor «a__b»+«c» y servidor «a»+«b__c») o si una
    # herramienta externa reclama el nombre de una nativa: no se ofrece ninguno de los implicados, con independencia del orden.
    ambiguos = {n for n, d in reclamos.items() if len(d) > 1 or (n in nativas and any(x[0] != reserved_server for x in d))}
    if ambiguos:
        logging.getLogger("andromeda.mcp.gateway").warning("nombres de herramienta MCP ambiguos, no se ofrecen: %s", sorted(ambiguos))
    out, mapa = [], {}
    for t, nombre, alias in plan:
        if t.server_id == reserved_server:
            out.append(replace(t, name=nombre, description=t.description))
            mapa[nombre] = (t.server_id, t.name)
            continue
        if nombre in ambiguos:
            continue
        if nombre in mapa:                                  # misma herramienta repetida en el mismo servidor: una sola
            continue
        desc, _m = sanitize_description(t.description)
        mapa[nombre] = (t.server_id, t.name)
        out.append(replace(t, name=nombre, description=desc, input_schema=_clean_schema(t.input_schema)))
        if alias not in ambiguos:                           # la forma calificada SIEMPRE resuelve (aunque se exponga la corta)
            mapa.setdefault(alias, (t.server_id, t.name))
    return out, mapa


def review_reasons(tool) -> list[str]:
    motivos = sanitize_description(getattr(tool, "description", "") or "")[1]
    for texto in _schema_texts(getattr(tool, "input_schema", None) or {}):      # HF121-10: los parámetros también llegan al modelo
        vis = _textsafe.sanitize(texto)
        if vis.removed:
            motivos.append("caracteres invisibles en un parámetro")
        if _OVERRIDE.search(vis.text):
            motivos.append("patrón de inyección en un parámetro")
    return list(dict.fromkeys(motivos))


def review_key(tool) -> str:
    from app.security.tool_fingerprint import fingerprint
    return fingerprint(tool.name, tool.description or "", getattr(tool, "input_schema", None))


# ── Aceptaciones de descripciones en revisión ─────────────────────────────────────────────────────
class ReviewStore:
    """Herramientas en revisión que el usuario aceptó (por huella: si cambia la descripción, vuelve a revisión)."""

    def __init__(self, data_dir: Path | str):
        self.path = Path(data_dir) / "mcp_review.json"
        self._lock = threading.Lock()

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def accepted(self, server_id: str, tool) -> bool:
        return review_key(tool) in (self._load().get(server_id) or [])

    def accept(self, server_id: str, tool) -> None:
        with self._lock:
            d = self._load()
            lst = d.setdefault(server_id, [])
            k = review_key(tool)
            if k not in lst:
                lst.append(k)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            from app.platform_support.fsutil import atomic_write_json  # CORE-04
            atomic_write_json(self.path, d)


# ── Auditoría: vive en core/audit.py (la comparten la pasarela MCP y el motor de permisos) ───────────
from app.platform_support.audit import AuditLog  # noqa: E402,F401
