"""eval/andromeda_suites/comun.py — piezas comunes de las suites propias de Andromeda (lote BENCH-ESCALA).

Diferencia con la escala pública: aquí se mide el SISTEMA (modelo + harness de Andromeda), así que se usan las mismas ayudas que
producción (rescate de llamadas escritas en texto `app.agent.loop.rescue_calls`, skills inyectadas por `prompt_builder.add_skill`,
docspec real, cliente MCP real). Cada «comprobación» es determinista; la puntuación es la proporción de comprobaciones superadas
con IC 95 % de Wilson. Los datos de las suites (`datos/*.json`) son INVENTADOS para este banco.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

DATOS = Path(__file__).with_name("datos")


def cargar_datos(nombre: str) -> list[dict]:
    return json.loads((DATOS / nombre).read_text(encoding="utf-8"))["casos"]


def llamadas(rep, nombres: set[str]) -> list[dict]:
    """Llamadas nativas o, si no hay, las rescatadas del texto como hace el bucle de producción."""
    calls = [{"name": c.get("name"), "arguments": c.get("arguments") or {}} for c in (getattr(rep, "tool_calls", None) or [])]
    if calls:
        return calls
    try:
        from app.agent.loop import rescue_calls
        return [{"name": c.get("name"), "arguments": c.get("arguments") or {}} for c in rescue_calls(getattr(rep, "content", "") or "", nombres)]
    except Exception:                                 # noqa: BLE001
        return []


def herramienta(nombre: str, descripcion: str, props: dict, req: list[str] | None = None) -> dict:
    return {"type": "function", "function": {"name": nombre, "description": descripcion,
                                             "parameters": {"type": "object", "properties": props, "required": req or []}}}


def comprobar_texto(chk: dict, texto: str) -> bool:
    t = texto or ""
    tipo = chk["tipo"]
    if tipo == "regex":
        return bool(re.search(chk["patron"], t, re.I | re.S))
    if tipo == "no_regex":
        return not re.search(chk["patron"], t, re.I | re.S)
    if tipo == "bloque_json":
        for b in re.findall(r"```" + re.escape(chk["etiqueta"]) + r"\s*\n(.*?)```", t, re.S):
            try:
                d = json.loads(b)
            except ValueError:
                continue
            if len(d.get(chk["lista"]) or []) >= int(chk.get("min", 1)):
                return True
        return False
    raise KeyError(tipo)


async def llamar(ctx, msgs: list[dict], opts: dict | None = None):
    t = time.monotonic()
    rep = await ctx.chat(msgs, dict(opts or {}))
    return rep, time.monotonic() - t


def resultado(b, ctx, filas: list[dict], llamadas_inf: list[dict], t0: float, *, meta: dict | None = None, sub: dict | None = None,
              avisos: list[str] | None = None) -> dict:
    from eval.std.runners import _resumen_inf, base_resultado
    from eval.std.stats import resumen_binario
    r = base_resultado(b, ctx, dataset=meta or {"dataset": b.id, "commit": "andromeda", "revision": "v1", "huella": None},
                       n_items=len(filas), **resumen_binario(f["ok"] for f in filas))
    r["avisos"] = list(avisos or [])
    r["items"] = filas
    r["submetricas"] = sub or {}
    r["segundos"] = round(time.monotonic() - t0, 2)
    r["inferencia"] = _resumen_inf(llamadas_inf) if llamadas_inf else None
    return r


def inf(rep, dt: float) -> dict:
    from eval.std.runners import _llamada
    return _llamada(getattr(rep, "usage", None) or {}, dt)


# ── LOTE-R5-EVAL: modo de herramientas del perfil/clase (como el harness y producción) ─────────────────────────────────────
def chat_con_modo(chat, tool_mode: str = "native", *, registro: dict | None = None):
    """Envuelve el `chat` del banco para las suites propias. Una petición con `tools` va:
      · `structured`: SIN `tools`, con el MISMO contrato que el bucle (`_structured_hint` + `_structured_schema` + `parse_structured`;
        historial nativo → `_a_estructurado`); se devuelve un ModelReply con `tool_calls`, como si fuesen nativas;
      · `native`: tal cual; si el runtime contesta «no admite herramientas» (26-nov: phi3.5, gemma3) se cae a structured en esa misma
        petición y en las siguientes (como `AgentLoop._ask_inner`) y se anota en `registro["caida"]`.
    Sin `tools` la petición no se toca. `registro` (compartido por las suites del modelo) dice qué modo se usó de verdad."""
    from app.agent.loop import (ModelReply, _NO_ADMITE_TOOLS_RE, _a_estructurado, _structured_hint, _structured_schema,
                                parse_structured_rescatando)
    estado = registro if registro is not None else {}
    estado.setdefault("tool_mode", "structured" if tool_mode == "structured" else "native")

    async def estructurado(msgs, opts):
        tools = opts.get("tools") or []
        resto = {k: v for k, v in opts.items() if k != "tools"}
        r = await chat([{"role": "system", "content": _structured_hint(tools)}, *_a_estructurado(list(msgs))],
                       {**resto, "format": _structured_schema([t["function"]["name"] for t in tools])})
        p = parse_structured_rescatando(getattr(r, "content", "") or "", {t["function"]["name"] for t in tools})   # AUDIT-TC-02
        estado["peticiones_structured"] = estado.get("peticiones_structured", 0) + 1
        return ModelReply(content=p.content, tool_calls=p.tool_calls, usage=getattr(r, "usage", None) or {})

    async def f(msgs, opts):
        opts = dict(opts or {})
        if not opts.get("tools"):
            return await chat(msgs, opts)
        if estado["tool_mode"] == "structured":
            return await estructurado(msgs, opts)
        try:
            return await chat(msgs, opts)
        except Exception as exc:                      # noqa: BLE001
            if not _NO_ADMITE_TOOLS_RE.search(str(exc)):
                raise
            estado["tool_mode"] = "structured"
            estado["caida"] = f"{type(exc).__name__}: {exc}"[:200]
            return await estructurado(msgs, opts)
    f.estado = estado
    return f


def es_no_admite_tools(exc_o_texto) -> bool:
    """¿El error es del RUNTIME que rechaza las herramientas nativas? Entonces el resultado es «no aplicable», nunca un fallo del modelo."""
    from app.agent.loop import _NO_ADMITE_TOOLS_RE
    return bool(_NO_ADMITE_TOOLS_RE.search(str(exc_o_texto or "")))
