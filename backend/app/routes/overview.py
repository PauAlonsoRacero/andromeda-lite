"""Resumen en audio (1.3): convierte un texto largo en un guion corto de dos locutores (o un narrador) para leerlo en voz alta.

Una sola llamada al modelo local, sin herramientas, memoria ni red. Solo devuelve el guion; la voz la pone el sistema
(speechSynthesis) en la interfaz, así que no se descarga ni se envía ningún audio.
"""
from __future__ import annotations

import json
import re

import httpx
from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from app.routes.improve import _pick_model

router = APIRouter(prefix="/api/overview", tags=["Overview"])

MAX_IN = 12000
MAX_TURNS = 14
MAX_TURN_CHARS = 320
STYLES = ("dialogue", "narration")

_COMUN = ("Write in the SAME language as the source text. Spoken style: short sentences, no markdown, no lists, no code, no URLs, "
          "no emojis, numbers written so they can be read aloud. Only use facts present in the text; do not invent. ")
SYSTEM_DIALOGUE = ("You turn a text into a short podcast-style conversation between two hosts, A and B, who explain the key "
                   "ideas to a listener: A introduces and explains, B asks, reacts and adds. " + _COMUN +
                   f"Use between 6 and {MAX_TURNS} turns, each under {MAX_TURN_CHARS} characters. "
                   'Reply with ONLY a JSON array like [{"s":"A","t":"..."},{"s":"B","t":"..."}].')
SYSTEM_NARRATION = ("You turn a text into a short spoken summary read by one narrator. " + _COMUN +
                    f"Use between 4 and {MAX_TURNS} paragraphs, each under {MAX_TURN_CHARS} characters. "
                    'Reply with ONLY a JSON array of strings.')


def _limpia(t: str) -> str:
    t = re.sub(r"[*_`#>]+", "", t or "")
    return re.sub(r"\s+", " ", t).strip()[:MAX_TURN_CHARS]


def parse_script(text: str, style: str) -> list[dict]:
    """Guion → [{"s": "A"|"B", "t": texto}]. Admite JSON o líneas «A: …». Vacío si no hay nada aprovechable."""
    t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    items: list = []
    m = re.search(r"\[.*\]", t, flags=re.S)
    if m:
        try:
            arr = json.loads(m.group(0))
            if isinstance(arr, list):
                items = arr
        except ValueError:
            items = []
    out: list[dict] = []

    def add(speaker: str, txt) -> None:
        txt = _limpia(txt) if isinstance(txt, str) else ""
        if txt and len(out) < MAX_TURNS:
            out.append({"s": speaker if style == "dialogue" and speaker in ("A", "B") else "A", "t": txt})

    if items:
        for i, it in enumerate(items):
            if isinstance(it, dict):
                add(str(it.get("s") or it.get("speaker") or ("A" if i % 2 == 0 else "B")).strip().upper()[:1], it.get("t") or it.get("text"))
            elif isinstance(it, str):
                add("A" if i % 2 == 0 else "B", it)
    else:
        for i, ln in enumerate(t.splitlines()):
            mm = re.match(r"^\s*(?:\*\*)?([AB])(?:\*\*)?\s*[:：]\s*(.+)$", ln)
            if mm:
                add(mm.group(1), mm.group(2))
            elif ln.strip() and style == "narration":
                add("A", ln)
    return out


@router.post("")
async def overview(request: Request, body: dict = Body(...)) -> JSONResponse:
    text, style = body.get("text"), body.get("style") or "dialogue"
    if not isinstance(text, str) or len(text.strip()) < 40:
        raise HTTPException(400, "hace falta un texto más largo")
    if style not in STYLES:
        raise HTTPException(400, "estilo no válido")
    model = _pick_model(request, body.get("model") if isinstance(body.get("model"), str) else None)
    if not model:
        raise HTTPException(409, "no hay ningún modelo instalado")
    base = request.app.state.settings.ollama_base_url.rstrip("/")
    payload = {"model": model, "stream": False, "keep_alive": "30m",
               "messages": [{"role": "system", "content": SYSTEM_DIALOGUE if style == "dialogue" else SYSTEM_NARRATION},
                            {"role": "user", "content": text.strip()[:MAX_IN]}],
               "options": {"temperature": 0.6, "num_predict": 1800}}
    try:
        await __import__("app.providers.single_model", fromlist=["ensure_logged"]).ensure_logged(base, model, donde="resumen")   # un solo LLM
        async with httpx.AsyncClient(timeout=180.0, trust_env=False) as c:
            r = await c.post(f"{base}/api/chat", json=payload)
            r.raise_for_status()
            texto = (r.json().get("message") or {}).get("content") or ""
    except Exception as exc:                                  # noqa: BLE001
        raise HTTPException(502, f"el modelo no respondió: {type(exc).__name__}") from exc
    script = parse_script(texto, style)
    if not script:
        return JSONResponse({"script": [], "model": model, "reason": "sin_guion"})
    return JSONResponse({"script": script, "model": model, "style": style})
