"""Sesiones de otras herramientas (JSONL de Claude Code) → copia SOLO LECTURA. Solo texto de usuario y asistente: las llamadas a
herramientas y sus resultados no se importan, y el archivo no lleva permisos, modo ni herramientas permitidas."""
from __future__ import annotations

import json
from pathlib import Path

MAX_MESSAGES = 500
MAX_TEXT = 20_000
MAX_BYTES = 8 * 1024 * 1024


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text").strip()
    return ""


def parse_jsonl(path: Path) -> dict:
    msgs: list[dict] = []
    try:
        raw = Path(path).read_bytes()[:MAX_BYTES].decode("utf-8", "replace")
    except OSError:
        raw = ""
    for line in raw.splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if not isinstance(o, dict) or o.get("isMeta") or not isinstance(o.get("message"), dict):
            continue
        role = o["message"].get("role")
        text = _text(o["message"].get("content"))
        if role in ("user", "assistant") and text:
            msgs.append({"role": role, "text": text[:MAX_TEXT]})
        if len(msgs) >= MAX_MESSAGES:
            break
    first = next((m["text"] for m in msgs if m["role"] == "user"), "")
    return {"title": (first.strip().splitlines() or ["Sesión importada"])[0][:80] or "Sesión importada", "messages": msgs}


def record(parsed: dict, source: str, session_id: str, import_id: str) -> dict:
    return {"id": f"{import_id}-{session_id}", "title": parsed["title"], "source": source, "imported": True, "readonly": True,
            "trust": "untrusted", "messages": parsed["messages"]}
