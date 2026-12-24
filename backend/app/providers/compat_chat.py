"""Chat del bucle del agente por un servidor LOCAL compatible con OpenAI (llama.cpp, MLX, LM Studio, vLLM…) declarado en
config/providers.yaml. Antes el agente —y con él el chat de los entornos— solo sabía hablar con Ollama."""
from __future__ import annotations

import asyncio
import json
import re

from app.providers.turn import ChatFn, ModelReply


def openai_messages(messages: list[dict]) -> list[dict]:
    """Historial del bucle (forma de Ollama) → forma de OpenAI: identificador en cada llamada, argumentos como texto e imágenes en partes."""
    out: list[dict] = []
    abiertas: list[tuple[str, str]] = []                 # (id, nombre) de llamadas que esperan su resultado
    n = 0
    for m in messages:
        role, content = m.get("role"), m.get("content") or ""
        if role == "assistant" and m.get("tool_calls"):
            calls, abiertas = [], []
            for tc in m["tool_calls"]:
                fn = tc.get("function") or tc
                args = fn.get("arguments")
                n += 1
                cid = str(tc.get("id") or f"call_{n}")
                calls.append({"id": cid, "type": "function", "function": {
                    "name": str(fn.get("name") or ""), "arguments": args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)}})
                abiertas.append((cid, str(fn.get("name") or "")))
            out.append({"role": "assistant", "content": content, "tool_calls": calls})
        elif role == "tool":
            nombre = str(m.get("name") or m.get("tool_name") or "")
            i = next((k for k, (_, x) in enumerate(abiertas) if x == nombre), 0 if abiertas else -1)
            if i < 0:                                    # resultado sin llamada (historial recortado): el servidor lo rechazaría
                out.append({"role": "user", "content": f"[Resultado de {nombre or 'herramienta'}]\n{content}"})
            else:
                out.append({"role": "tool", "tool_call_id": abiertas.pop(i)[0], "content": content})
        elif m.get("images"):
            out.append({"role": role, "content": [{"type": "text", "text": content}] + [
                {"type": "image_url", "image_url": {"url": x if str(x).startswith("data:") else f"data:image/png;base64,{x}"}} for x in m["images"]]})
        else:
            out.append({"role": role, "content": content})
    return out


def local_compat_chat(model: str, options: dict | None = None) -> ChatFn | None:
    """ChatFn si el modelo es de un proveedor compatible con OpenAI de ESTA máquina; None = lo sirve Ollama. Un proveedor remoto
    tampoco entra: el agente envía archivos y resultados de herramientas, y eso no sale de la máquina."""
    from app.providers.registry import provider_for
    try:
        prov, name = provider_for(model)
    except Exception:                                    # noqa: BLE001 — registro ilegible: el camino de siempre
        return None
    if prov.kind != "openai_compat" or not prov.local:
        return None

    async def chat(messages: list[dict], opts: dict) -> ModelReply:
        from app.providers import gen_limits, single_model
        o = {k: v for k, v in {**(options or {}), **(opts.get("options") or {})}.items() if k in ("temperature", "top_p", "seed", "num_predict")}
        if opts.get("output_cap"):
            o["num_predict"] = int(opts["output_cap"])
        tope = gen_limits.resolve(model)["max_call_seconds"]
        try:
            async with single_model.generation_slot(prov.base_url, name):
                r = await asyncio.wait_for(prov.chat(name, openai_messages(messages), tools=opts.get("tools"), format=opts.get("format"), options=o),
                                           timeout=float(tope) if tope else None)
        except (asyncio.TimeoutError, TimeoutError):
            return ModelReply(usage={"done_reason": "time", "truncated": "time", "max_call_seconds": tope})
        text = re.sub(r"<think>.*?</think>", "", r.content or "", flags=re.S | re.I).strip()
        fin = ((r.raw.get("choices") or [{}])[0] or {}).get("finish_reason")
        usage = {k: v for k, v in {"prompt_eval_count": r.prompt_tokens, "eval_count": r.completion_tokens, "done_reason": fin,
                                   "truncated": "length" if fin == "length" else None}.items() if v is not None}
        calls = [] if fin == "length" else [{"name": c["function"]["name"], "arguments": c["function"]["arguments"]} for c in r.tool_calls]
        if text and callable(opts.get("on_delta")):
            opts["on_delta"](text)
        return ModelReply(content=text, tool_calls=calls, usage=usage)
    return chat
