"""supersede.py — CTX-15D-1: resultados de herramientas SUSTITUIDOS u OBSOLETOS fuera del contexto, sin modelo.

Técnica (investigación del 15-dic, ver docs/contexto-tokens-15dic.md): antes de resumir, lo más barato y fiable es quitar lo que
YA NO APORTA porque otra observación lo reemplaza. Inspirado en el desalojo estructurado por dependencias (CWL, «Beyond Compaction»,
2026: lo que ya vive en el entorno se desaloja primero, sin LLM) y en el enmascaramiento de observaciones (JetBrains, NeurIPS 2025).

Tres casos, de menor a mayor riesgo:
  ① duplicado  — la MISMA llamada (herramienta + argumentos) devolvió el MISMO texto más tarde: el antiguo es redundante (sin pérdida).
  ② relectura  — el mismo archivo/tramo se volvió a leer más tarde: manda la lectura posterior.
  ③ obsoleto   — un archivo leído se modificó DESPUÉS (write_file, edit_file, apply_patch, delete, move, copy): esa lectura ya no
                 describe el archivo. Solo fuera de los `protect_messages` últimos (puede seguir haciendo falta para editar).
El marcador dice qué pasó y, si hay `archive`, lleva el id para recuperarlo con read_tool_result (nada se pierde en silencio).
Solo modo NATIVO (role=tool emparejado con tool_calls): en los otros modos no hay estructura fiable y no se toca nada.
No modifica la lista de entrada. Apagable con ANDROMEDA_CTX_SUPERSEDE=0.
"""
from __future__ import annotations

import hashlib
import json
import os

SUPERSEDED_MARK = "[resultado sustituido]"
STALE_MARK = "[lectura obsoleta]"
MIN_CHARS = 200                     # por debajo, el marcador no compensa
_READS = {"read_file": "path", "list_dir": "path", "esquema_archivo": "path", "read_symbol": "path"}
_WRITES = {"write_file": ("path",), "edit_file": ("path",), "apply_patch": ("path",), "delete": ("path",),
           "copy": ("dst",), "move": ("src", "dst")}


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_CTX_SUPERSEDE", "").strip().lower() not in ("0", "false", "no", "off")


def _args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            v = json.loads(raw)
            return v if isinstance(v, dict) else {}
        except ValueError:
            return {}
    return {}


def _norm_path(p) -> str:
    s = str(p or "").strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.rstrip("/")


def _pairs(messages: list[dict]) -> list[tuple[int, str, dict]]:
    """(índice del mensaje role=tool, herramienta, argumentos) en orden."""
    out: list[tuple[int, str, dict]] = []
    calls: list[dict] = []
    seq = 0
    for i, m in enumerate(messages):
        if m.get("role") == "assistant" and m.get("tool_calls"):
            calls, seq = list(m["tool_calls"]), 0
        elif m.get("role") == "tool":
            fn = (calls[seq].get("function") if seq < len(calls) else None) or {}
            args = m.get("args") if isinstance(m.get("args"), dict) else _args(fn.get("arguments"))
            out.append((i, str(m.get("tool_name") or m.get("name") or fn.get("name") or ""), args))
            seq += 1
    return out


def _key(name: str, args: dict) -> str:
    return name + "\x00" + json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)


def _marker(kind: str, name: str, args: dict, later: int, chars: int, aid: str | None) -> str:
    v = args.get("path") or args.get("command") or args.get("query") or ""
    arg = f" {str(v)[:80]}" if v else ""
    if kind == "dup":
        why = f"{SUPERSEDED_MARK} `{name}{arg}` devolvió lo mismo más adelante (mensaje {later})"
    elif kind == "reread":
        why = f"{SUPERSEDED_MARK} `{name}{arg}` se volvió a leer más adelante (mensaje {later}); vale la lectura posterior"
    else:
        why = f"{STALE_MARK} `{name}{arg}`: el archivo se modificó después (mensaje {later}); vuelve a leerlo si lo necesitas"
    rec = f"; id={aid}, recupérala con read_tool_result(id=\"{aid}\")" if aid else ""
    return f"{why} ({chars} caracteres{rec})."


def elide_superseded(messages: list[dict], *, protect_messages: int = 4, archive=None, exclude=None,
                     est=None) -> tuple[list[dict], dict]:
    """Devuelve (mensajes, info). info: {"elided": n, "duplicates", "rereads", "stale", "saved_chars", "saved_tokens"}."""
    info = {"elided": 0, "duplicates": 0, "rereads": 0, "stale": 0, "saved_chars": 0, "saved_tokens": 0}
    if not enabled() or not messages:
        return messages, info
    pairs = _pairs(messages)
    if len(pairs) < 2:
        return messages, info
    n = len(messages)
    limite_obsoleto = n - max(0, protect_messages)

    def _excl(name: str) -> bool:
        try:
            return bool(exclude(name)) if exclude is not None else False
        except Exception:                                   # noqa: BLE001 — ante la duda, no se toca
            return True

    decision: dict[int, tuple[str, int]] = {}
    ultimo_igual: dict[str, tuple[int, str]] = {}          # clave → (índice posterior, hash del contenido)
    ultima_lectura: dict[tuple[str, str], int] = {}         # (herramienta, ruta) → índice posterior
    escritura_posterior: dict[str, int] = {}                # ruta → índice de la primera escritura posterior conocida
    for i, name, args in reversed(pairs):                    # de lo más reciente a lo más antiguo
        content = str(messages[i].get("content", ""))
        if name in _WRITES:
            for campo in _WRITES[name]:
                p = _norm_path(args.get(campo))
                if p:
                    escritura_posterior[p] = i
            continue
        if _excl(name) or len(content) < MIN_CHARS or SUPERSEDED_MARK in content or STALE_MARK in content:
            k = _key(name, args)
            ultimo_igual.setdefault(k, (i, hashlib.sha256(content.encode()).hexdigest()))
            continue
        k = _key(name, args)
        h = hashlib.sha256(content.encode()).hexdigest()
        if k in ultimo_igual and ultimo_igual[k][1] == h:
            decision[i] = ("dup", ultimo_igual[k][0])
        elif name in _READS:
            p = _norm_path(args.get(_READS[name]))
            rango = (args.get("offset"), args.get("limit"))
            if p and (name, p) in ultima_lectura and rango == (None, None):
                decision[i] = ("reread", ultima_lectura[(name, p)])
            elif p and p in escritura_posterior and i < limite_obsoleto:
                decision[i] = ("stale", escritura_posterior[p])
        ultimo_igual[k] = (i, h)
        if name in _READS:
            p = _norm_path(args.get(_READS[name]))
            if p and (args.get("offset"), args.get("limit")) == (None, None):
                ultima_lectura[(name, p)] = i
    if not decision:
        return messages, info
    out = [dict(m) for m in messages]
    by_idx = {i: (name, args) for i, name, args in pairs}
    for i, (kind, later) in sorted(decision.items()):
        name, args = by_idx[i]
        c = str(out[i].get("content", ""))
        aid = None
        if archive is not None and kind != "dup":           # un duplicado sigue literal en el mensaje posterior
            try:
                aid = archive(name, c)
            except Exception:                               # noqa: BLE001 — archivar nunca rompe la limpieza
                aid = None
        nuevo = _marker(kind, name, args, later, len(c), aid)
        if len(nuevo) >= len(c):
            continue
        out[i]["content"] = nuevo
        info["elided"] += 1
        info[{"dup": "duplicates", "reread": "rereads", "stale": "stale"}[kind]] += 1
        info["saved_chars"] += len(c) - len(nuevo)
        if est is not None:
            info["saved_tokens"] += est(c) - est(nuevo)
    if not info["elided"]:
        return messages, info
    return out, info
