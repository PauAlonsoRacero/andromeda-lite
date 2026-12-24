"""Sugerencias de seguimiento (1.3): tras una respuesta, propone 3 preguntas cortas que el usuario podría hacer a continuación.

Una sola llamada corta al modelo local (sin herramientas, sin memoria, sin red). Es opcional (el cliente solo la pide si el
ajuste está activo) y nunca envía nada por el usuario: solo devuelve texto que se pinta como botones.
"""
from __future__ import annotations

import json
import re

import httpx
from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from app.routes.improve import _pick_model

router = APIRouter(prefix="/api/suggest", tags=["Suggest"])

MAX_CTX = 3000          # caracteres de cada mensaje que se le pasan al modelo
MAX_ITEM = 140
SYSTEM = (
    "Given the last exchange between a user and an AI assistant, suggest 3 short follow-up messages the USER might "
    "send next. Same language as the user. Each under 80 characters, specific to the conversation, phrased as the user "
    "would write them (questions or requests, never answers). Reply with ONLY a JSON array of 3 strings."
)


def parse_suggestions(text: str, previous: str = "") -> list[str]:
    """Extrae hasta 3 sugerencias de la respuesta del modelo (JSON, o una por línea). Descarta vacías, repetidas y enormes."""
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
    if not items:
        items = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", ln) for ln in t.splitlines()]
    out: list[str] = []
    vistos = {previous.strip().lower()}
    for it in items:
        if not isinstance(it, str):
            continue
        s = it.strip().strip("\"'“”`").strip()
        if not s or len(s) > MAX_ITEM or s.lower() in vistos:
            continue
        vistos.add(s.lower())
        out.append(s)
        if len(out) == 3:
            break
    return out


@router.post("")
async def suggest(request: Request, body: dict = Body(...)) -> JSONResponse:
    user, assistant = body.get("user"), body.get("assistant")
    if not isinstance(assistant, str) or not assistant.strip():
        raise HTTPException(400, "falta la respuesta")
    if user is not None and not isinstance(user, str):
        raise HTTPException(400, "formato no válido")
    model = _pick_model(request, body.get("model") if isinstance(body.get("model"), str) else None)
    if not model:
        raise HTTPException(409, "no hay ningún modelo instalado")
    user = (user or "")[:MAX_CTX]
    base = request.app.state.settings.ollama_base_url.rstrip("/")
    payload = {"model": model, "stream": False, "keep_alive": "30m",
               "messages": [{"role": "system", "content": SYSTEM},
                            {"role": "user", "content": f"USER:\n{user}\n\nASSISTANT:\n{assistant[:MAX_CTX]}"}],
               "options": {"temperature": 0.5, "num_predict": 200}}
    try:
        await __import__("app.providers.single_model", fromlist=["ensure_logged"]).ensure_logged(base, model, donde="sugerencias")   # un solo LLM
        async with httpx.AsyncClient(timeout=60.0, trust_env=False) as c:
            r = await c.post(f"{base}/api/chat", json=payload)
            r.raise_for_status()
            texto = (r.json().get("message") or {}).get("content") or ""
    except Exception as exc:                                  # noqa: BLE001
        raise HTTPException(502, f"el modelo no respondió: {type(exc).__name__}") from exc
    return JSONResponse({"suggestions": parse_suggestions(texto, user), "model": model})
