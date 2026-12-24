"""Importar exportaciones de chats de otras IAs (C60). Todo se lee en memoria, nunca se ejecuta ni se extrae a disco.

Formatos (de mi conocimiento de cada exportación; los ejemplos de los tests son sintéticos, no exportaciones reales):
  · ChatGPT  — «Exportar datos»: zip con conversations.json (o conversations-000.json…). Cada conversación es un árbol
               `mapping`; se sigue la rama activa (`current_node` hacia la raíz).
  · Claude   — «Exportar datos»: zip con conversations.json; `chat_messages` con `sender` human|assistant.
  · Gemini   — Google Takeout «Mi actividad» de Gemini (JSON): solo hay pares pregunta/respuesta sueltos, no conversaciones
               completas, y el formato lo he inferido: se importan como un chat por entrada y se avisa.
Perplexity y Comet no ofrecen exportación estructurada: no se soportan.
"""
from __future__ import annotations

import hashlib
import html as _html
import io
import json
import re
import zipfile
from datetime import datetime, timezone

MAX_CONVERSATIONS = 5000
MAX_MESSAGES = 2000
MAX_CONTENT = 200_000
MAX_TITLE = 120
MAX_ZIP_TOTAL = 400 * 1024 * 1024
MAX_FILE = 200 * 1024 * 1024
MAX_RAW = 100 * 1024 * 1024


class ImportError_(ValueError):
    """Exportación ilegible o no soportada (el texto se muestra al usuario)."""


def _iso(v) -> str:
    try:
        if isinstance(v, (int, float)) and v > 0:
            return datetime.fromtimestamp(float(v), tz=timezone.utc).isoformat().replace("+00:00", "Z")
        if isinstance(v, str) and v:
            return datetime.fromisoformat(v.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (ValueError, OSError, OverflowError):
        pass
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _cid(source: str, key: str) -> str:
    return f"imp-{source}-" + hashlib.sha1(key.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def _msg(source: str, cid: str, i: int, role: str, text: str, ts: str) -> dict:
    return {"id": f"{cid}-{i}", "role": role, "content": text[:MAX_CONTENT], "timestamp": ts,
            "metadata": {"imported_from": source}}


def _conv(source: str, key: str, title, created, updated, msgs: list[dict]) -> dict | None:
    msgs = [m for m in msgs if m["content"].strip()][:MAX_MESSAGES]
    if not msgs:
        return None
    cid = _cid(source, key)
    for n, m in enumerate(msgs):
        m["id"] = f"{cid}-{n}"
    t = (title if isinstance(title, str) and title.strip() else msgs[0]["content"]).strip().replace("\n", " ")
    return {"id": cid, "title": t[:MAX_TITLE], "createdAt": _iso(created), "updatedAt": _iso(updated or created), "messages": msgs}


# ── ChatGPT ─────────────────────────────────────────────────────────────────
def _gpt_text(content) -> str:
    if not isinstance(content, dict):
        return ""
    parts = content.get("parts")
    if isinstance(parts, list):
        out = []
        for p in parts:
            if isinstance(p, str):
                out.append(p)
            elif isinstance(p, dict):
                out.append(str(p.get("text") or "[adjunto no importado]"))
        return "\n".join(x for x in out if x)
    if isinstance(content.get("text"), str):
        return content["text"]
    return ""


def _from_chatgpt(items: list) -> tuple[list[dict], int, list[str]]:
    out, skipped, warn = [], 0, []
    for it in items:
        try:
            mapping, node = it["mapping"], it.get("current_node")
            if not node or node not in mapping:                       # sin rama activa: la hoja más reciente
                hojas = [k for k, v in mapping.items() if not v.get("children")]
                node = hojas[-1] if hojas else None
            cadena, vistos = [], set()
            while node and node in mapping and node not in vistos:
                vistos.add(node)
                cadena.append(mapping[node])
                node = mapping[node].get("parent")
            msgs = []
            for nodo in reversed(cadena):
                m = nodo.get("message")
                if not isinstance(m, dict):
                    continue
                role = (m.get("author") or {}).get("role")
                if role not in ("user", "assistant") or (m.get("metadata") or {}).get("is_visually_hidden_from_conversation"):
                    continue
                msgs.append(_msg("chatgpt", "", 0, role, _gpt_text(m.get("content")), _iso(m.get("create_time") or it.get("create_time"))))
            c = _conv("chatgpt", str(it.get("conversation_id") or it.get("id") or it.get("title")), it.get("title"),
                      it.get("create_time"), it.get("update_time"), msgs)
        except (KeyError, TypeError, AttributeError):
            c = None
        if c:
            out.append(c)
        else:
            skipped += 1
    return out, skipped, warn


# ── Claude ──────────────────────────────────────────────────────────────────
def _from_claude(items: list) -> tuple[list[dict], int, list[str]]:
    out, skipped = [], 0
    for it in items:
        try:
            msgs = []
            for m in it.get("chat_messages") or []:
                role = {"human": "user", "assistant": "assistant"}.get(m.get("sender"))
                if not role:
                    continue
                text = m.get("text") or ""
                if not text and isinstance(m.get("content"), list):
                    text = "\n".join(b.get("text", "") for b in m["content"] if isinstance(b, dict) and b.get("type") == "text")
                msgs.append(_msg("claude", "", 0, role, str(text), _iso(m.get("created_at"))))
            c = _conv("claude", str(it.get("uuid") or it.get("name")), it.get("name"), it.get("created_at"), it.get("updated_at"), msgs)
        except (TypeError, AttributeError):
            c = None
        if c:
            out.append(c)
        else:
            skipped += 1
    return out, skipped, []


# ── Gemini (Takeout) ────────────────────────────────────────────────────────
_TAGS = re.compile(r"<[^>]+>")


def _from_gemini(items: list) -> tuple[list[dict], int, list[str]]:
    out, skipped = [], 0
    for it in items:
        try:
            title = str(it.get("title") or "")
            m = re.match(r"^(Prompted|Has preguntado|Preguntaste|Ha preguntat)\s*(.*)$", title, re.S)
            pregunta = (m.group(2) if m else title).strip()
            resp = ""
            for h in it.get("safeHtmlItem") or []:
                if isinstance(h, dict) and h.get("html"):
                    resp += _html.unescape(_TAGS.sub("", re.sub(r"<(br|/p|/li)\s*/?>", "\n", h["html"]))).strip() + "\n"
            ts = _iso(it.get("time"))
            msgs = [_msg("gemini", "", 0, "user", pregunta, ts)]
            if resp.strip():
                msgs.append(_msg("gemini", "", 0, "assistant", resp.strip(), ts))
            c = _conv("gemini", ts + pregunta, None, it.get("time"), it.get("time"), msgs)
        except (TypeError, AttributeError):
            c = None
        if c:
            out.append(c)
        else:
            skipped += 1
    return out, skipped, ["Gemini (Takeout) no trae conversaciones completas: cada pregunta se importa como un chat aparte. Formato inferido, sin verificar con una exportación real."]


def _detect(items: list) -> str | None:
    for it in items[:20]:
        if not isinstance(it, dict):
            continue
        if "mapping" in it:
            return "chatgpt"
        if "chat_messages" in it:
            return "claude"
        if "safeHtmlItem" in it or ("header" in it and "Gemini" in str(it.get("header"))):
            return "gemini"
    return None


# ── API ─────────────────────────────────────────────────────────────────────
def _json_files(raw: bytes) -> list[bytes]:
    if len(raw) > MAX_RAW:
        raise ImportError_("el archivo es demasiado grande")
    if raw[:2] != b"PK":
        return [raw]
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ImportError_("el .zip no es válido") from exc
    infos = [i for i in z.infolist() if not i.is_dir()]
    if sum(i.file_size for i in infos) > MAX_ZIP_TOTAL:
        raise ImportError_("el .zip descomprimido es demasiado grande")
    out = []
    for i in infos:
        base = i.filename.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if not base.endswith(".json") or i.file_size > MAX_FILE:
            continue
        if base.startswith("conversations") or base in ("myactivity.json", "mi actividad.json", "miactividad.json") or "activity" in base or "actividad" in base:
            with z.open(i) as f:
                out.append(f.read(MAX_FILE + 1)[:MAX_FILE])
    if not out:
        raise ImportError_("no encuentro conversations.json en el .zip")
    return out


def parse_export(raw: bytes) -> dict:
    """Devuelve {source, conversations, skipped, warnings}. No toca el disco ni la base de datos."""
    convs, skipped, warns, sources = [], 0, [], set()
    for blob in _json_files(raw):
        try:
            data = json.loads(blob.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ImportError_("el JSON no es válido") from exc
        if isinstance(data, dict):
            data = data.get("conversations") if isinstance(data.get("conversations"), list) else [data]
        if not isinstance(data, list):
            raise ImportError_("formato no reconocido")
        src = _detect(data)
        if src is None:
            raise ImportError_("formato no reconocido (soporto ChatGPT, Claude y Gemini/Takeout)")
        sources.add(src)
        c, s, w = {"chatgpt": _from_chatgpt, "claude": _from_claude, "gemini": _from_gemini}[src](data)
        convs += c
        skipped += s
        warns += [x for x in w if x not in warns]
    if len(convs) > MAX_CONVERSATIONS:
        warns.append(f"hay {len(convs)} conversaciones: se importan las {MAX_CONVERSATIONS} más recientes")
        convs = sorted(convs, key=lambda c: c["updatedAt"], reverse=True)[:MAX_CONVERSATIONS]
    return {"source": "+".join(sorted(sources)), "conversations": convs, "skipped": skipped, "warnings": warns}
