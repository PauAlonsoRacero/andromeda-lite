"""tool_guard.py — AND-196 (Maestro 12): rescate, validación y reintentos de llamadas a herramientas locales.

Capa entre el harness y el backend de inferencia. `guard_inference(infer, messages, tools, model=…)`:
 1. sin `tools` → pasa de largo (una sola inferencia, sin tocar nada);
 2. toma las llamadas nativas o RESCATA las escritas en texto (JSON en bloque de código, `[TOOL_CALLS]nombre{args}`, XML
    `<tool_call>` / `<function=…>`) a la forma canónica `{"name", "arguments"}` (reutiliza `tool_parse.rescue_calls`);
 3. valida cada llamada contra el array `tools` (nombre existente, argumentos objeto, obligatorios, tipos);
 4. si algo falla, REINTENTA LA INFERENCIA (tope `MAX_RETRIES`=3) añadiendo el error como resultado de herramienta; nunca se
    reintenta ni se ejecuta una herramienta aquí: esta capa solo devuelve llamadas ya válidas (o un error claro tras el tope);
 5. herramienta sintética `respond` opcional (apagada): permite al modelo contestar con texto cuando debe llamar siempre a algo;
 6. cuenta rescates / reintentos / agotados por modelo (`STATS`, `snapshot()`), pensado para AND-171 (no existe en este repo).
No abre puertos ni red; el backend lo inyecta el llamante (`infer`).
"""
from __future__ import annotations

import re
import threading
from collections import defaultdict
from dataclasses import dataclass, field

from app.providers.tool_arguments import normalize_tool_name, validate_args
from app.agent.json_repair import parse_json
from app.providers.tool_parse import ModelReply, _es_eco, _llamadas_xml, _sin_blancos, rescue_calls, sin_think, textos_no_del_modelo

MAX_RETRIES = 3
RESPOND_NAME = "respond"
RESPOND_TOOL = {"type": "function", "function": {
    "name": RESPOND_NAME, "description": "Contesta al usuario con texto cuando no haga falta ninguna otra herramienta.",
    "parameters": {"type": "object", "properties": {"message": {"type": "string"}}, "required": ["message"]}}}

_MISTRAL_RE = re.compile(r"\[TOOL_CALLS\]\s*", re.I)
_INTENTO_RE = re.compile(r"\[TOOL_CALLS\]|<tool_call>|<function=|```\s*(?:json|tool_call|tool_code)", re.I)
_NAME_RE = re.compile(r"([A-Za-z_][\w.\-]*)\s*(?=[{(])")


class GuardStats:
    """Contadores por modelo (hilo-seguros, en memoria)."""
    KEYS = ("requests", "rescued", "retries", "exhausted", "invalid_calls")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._d: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(self.KEYS, 0))

    def add(self, model: str, key: str, n: int = 1) -> None:
        with self._lock:
            self._d[model or "?"][key] += n

    def snapshot(self) -> dict[str, dict[str, int]]:
        with self._lock:
            return {m: dict(v) for m, v in self._d.items()}

    def reset(self) -> None:
        with self._lock:
            self._d.clear()


STATS = GuardStats()


@dataclass
class GuardResult:
    content: str = ""
    calls: list[dict] = field(default_factory=list)       # canónicas y válidas: [{"name", "arguments"}]
    rescued: int = 0
    retries: int = 0
    error: str = ""                                       # no vacío = tope agotado: NO hay llamadas que ejecutar
    responded: bool = False                               # el modelo usó la herramienta sintética `respond`
    messages: list[dict] = field(default_factory=list)    # historial con los mensajes correctivos añadidos


def tool_names(tools: list[dict] | None) -> dict[str, dict]:
    """{nombre: parameters} del array `tools` (formato OpenAI `{"type":"function","function":{…}}` o plano)."""
    out: dict[str, dict] = {}
    for t in tools or []:
        fn = t.get("function") if isinstance(t, dict) and isinstance(t.get("function"), dict) else t
        if isinstance(fn, dict) and isinstance(fn.get("name"), str):
            p = fn.get("parameters") or fn.get("input_schema") or {}
            out[fn["name"]] = p if isinstance(p, dict) else {}
    return out


def rescue_mistral(texto: str, nombres: set[str], eco_de: list[str] | None = None) -> list[dict]:
    """`[TOOL_CALLS]nombre{args}` o `[TOOL_CALLS][{"name":…,"arguments":…}]` (Mistral). Argumentos por `json_repair`."""
    out: list[dict] = []
    ecos = [_sin_blancos(x) for x in (eco_de or []) if isinstance(x, str) and x]
    for m in _MISTRAL_RE.finditer(texto or ""):
        resto = texto[m.end():]
        if ecos and _es_eco(resto, ecos):                         # AME-043: cita de un archivo/web, no una llamada
            continue
        if resto.lstrip().startswith("["):
            r = parse_json(resto)
            for x in (r.value if r.ok and not r.truncated and isinstance(r.value, list) else []):   # truncado: nunca se completa
                fn = x.get("function") if isinstance(x, dict) and isinstance(x.get("function"), dict) else x
                if isinstance(fn, dict) and isinstance(fn.get("name"), str):
                    a = fn.get("arguments", fn.get("parameters", {}))
                    a = parse_json(a).value if isinstance(a, str) and parse_json(a).ok else a
                    out.append({"name": fn["name"], "arguments": a})
            continue
        n = _NAME_RE.match(resto.lstrip())
        if not n:
            continue
        cuerpo = resto.lstrip()[n.end():]
        r = parse_json(cuerpo) if cuerpo.startswith("{") else None
        if r and r.ok and not r.truncated and isinstance(r.value, dict):
            out.append({"name": n.group(1), "arguments": r.value})
    ok = []
    for c in out:
        nombre = normalize_tool_name(c["name"], nombres)
        ok.append({"name": nombre or c["name"], "arguments": c["arguments"]})
    return ok


def canonical_calls(reply: ModelReply, names: set[str], eco_de: list[str] | None = None) -> tuple[list[dict], int]:
    """Llamadas canónicas de una respuesta + cuántas hubo que rescatar del texto. Nativas primero; si no hay, rescate."""
    nat = []
    for c in reply.tool_calls or []:
        fn = c.get("function") if isinstance(c.get("function"), dict) else c
        args = fn.get("arguments", {})
        if isinstance(args, str):
            r = parse_json(args) if args.strip() else None
            args = r.value if r and r.ok else ({} if r is None else args)
        nat.append({"name": fn.get("name"), "arguments": args})
    if nat:
        return nat, 0
    t = sin_think(reply.content or "")
    res = rescue_calls(t, names, eco_de) or rescue_mistral(t, names, eco_de)
    ecos = [_sin_blancos(x) for x in (eco_de or []) if isinstance(x, str) and x]
    if not res and ecos and _es_eco(t, ecos):                     # AME-043: el texto entero es una cita de contenido externo
        return [], 0
    if not res:                                                   # `<function=…>` suelto, sin <tool_call> ni bloque
        res = [{"name": nn, "arguments": c["arguments"]} for c in _llamadas_xml(t)
               if (nn := normalize_tool_name(c["name"], names))]
    if not res and t.lstrip()[:1] in ("`", "{", "["):
        r = parse_json(t)                                         # JSON truncado/con prosa que el parser tolerante no leyó
        for x in (r.value if r.ok and isinstance(r.value, list) else [r.value] if r.ok else []):
            fn = x.get("function") if isinstance(x, dict) and isinstance(x.get("function"), dict) else x
            if isinstance(fn, dict) and isinstance(fn.get("name"), str) and not r.truncated:
                nombre = normalize_tool_name(fn["name"], names)
                a = fn.get("arguments", fn.get("parameters", {}))
                if nombre and isinstance(a, dict):
                    res.append({"name": nombre, "arguments": a})
    return res, len(res)


def validate_call(call: dict, specs: dict[str, dict]) -> list[str]:
    """Problemas de una llamada (lista vacía = válida)."""
    name, args = call.get("name"), call.get("arguments")
    if not isinstance(name, str) or name not in specs:
        cerca = normalize_tool_name(name, list(specs)) if isinstance(name, str) else None
        return [f"la herramienta «{name}» no existe" + (f" (¿«{cerca}»?)" if cerca else "")
                + ". Herramientas disponibles: " + ", ".join(sorted(specs))]
    if not isinstance(args, dict):
        return [f"los argumentos de «{name}» deben ser un objeto JSON"]
    params = specs[name]
    miss = [k for k in params.get("required") or [] if k not in args]
    out = [f"falta el argumento obligatorio «{k}» en «{name}»" for k in miss]
    return out + validate_args(name, params, args)


def corrective_message(problemas: list[str], n: int, tope: int) -> str:
    return (f"Error de formato en tu llamada a herramientas (intento {n}/{tope}). No se ha ejecutado nada. "
            + " ".join(problemas[:6]) + " Responde de nuevo con una llamada válida usando el canal de herramientas.")


async def guard_inference(infer, messages: list[dict], tools: list[dict] | None, *, model: str = "", max_retries: int = MAX_RETRIES,
                          synthetic_respond: bool = False, stats: GuardStats = STATS) -> GuardResult:
    """`infer(messages, tools) -> ModelReply` (corrutina). Devuelve llamadas válidas, texto final o un error tras el tope."""
    msgs = list(messages)
    if not tools:                                                  # sin herramientas: la capa no existe
        r = await infer(msgs, tools)
        return GuardResult(content=r.content, messages=msgs)
    stats.add(model, "requests")
    tl = list(tools) + ([RESPOND_TOOL] if synthetic_respond and RESPOND_NAME not in tool_names(tools) else [])
    specs = tool_names(tl)
    tope = max(0, min(int(max_retries), MAX_RETRIES))
    rescued_total = retries = 0
    problemas: list[str] = []
    ecos = textos_no_del_modelo(messages)                         # AME-043: lo que el modelo LEYÓ (web/archivos) nunca es una llamada
    for intento in range(tope + 1):
        reply = await infer(msgs, tl)
        calls, resc = canonical_calls(reply, set(specs), ecos)
        problemas = []
        if calls:
            for c in calls:
                problemas += validate_call(c, specs)
        elif _INTENTO_RE.search(sin_think(reply.content or "")):
            problemas = ["Parece que intentaste llamar a una herramienta, pero el formato no se pudo leer."]
        elif synthetic_respond and reply.content.strip():
            problemas = [f"Debes llamar a una herramienta; usa «{RESPOND_NAME}» para contestar con texto."]
        if not problemas:
            if resc:
                stats.add(model, "rescued", resc)
                rescued_total += resc
            rsp = [c for c in calls if c["name"] == RESPOND_NAME]
            if rsp and synthetic_respond:
                return GuardResult(content=str(rsp[0]["arguments"].get("message", "")), rescued=rescued_total, retries=retries,
                                   responded=True, messages=msgs)
            return GuardResult(content=reply.content or "", calls=calls, rescued=rescued_total, retries=retries, messages=msgs)
        stats.add(model, "invalid_calls")
        if intento >= tope:
            break
        retries += 1
        stats.add(model, "retries")
        msgs.append({"role": "assistant", "content": reply.content or "",
                     **({"tool_calls": reply.tool_calls} if reply.tool_calls else {})})
        msgs.append({"role": "tool", "name": (calls[0]["name"] if calls and isinstance(calls[0].get("name"), str) else "tool_error"),
                     "content": corrective_message(problemas, intento + 1, tope)})
    stats.add(model, "exhausted")
    return GuardResult(error="El modelo no produjo una llamada a herramienta válida tras "
                       f"{retries} reintentos: " + " ".join(problemas[:3]), rescued=rescued_total, retries=retries, messages=msgs)


__all__ = ["guard_inference", "GuardResult", "GuardStats", "STATS", "canonical_calls", "validate_call", "rescue_mistral",
           "tool_names", "RESPOND_TOOL", "MAX_RETRIES"]
