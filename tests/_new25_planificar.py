"""Ayudas compartidas por los tests NEW-25/27/28/52: ejecuciones «con planificación completa» de una skill con el bucle REAL del
agente y un modelo guionizado, registradas en el registro de eventos REAL (lo mismo que deja la app)."""
import asyncio

from app.agent.loop import AgentLoop, ModelReply

SKILL = "resumir-nota"
TOK_PLAN = {"prompt_eval_count": 400, "eval_count": 50}      # por llamada al modelo al planificar (3 llamadas por tarea)
TOK_AGENT = {"tokens_in": 120, "tokens_out": 20}             # el paso de agente del workflow (1 llamada)


def resumen(texto: str) -> str:
    """Lo que «decide» el modelo (el paso que requiere criterio): igual al planificar y en el paso de agente del workflow."""
    linea = next((ln for ln in texto.splitlines() if "TITULO:" in ln), "TITULO: ?")
    return "RESUMEN: " + linea.split("TITULO:", 1)[1].strip().upper()


def planificar(reg, ctx, eventlog, session, src, dst, *, falla=False):
    """Una tarea completa: el modelo planifica leer → resumir → escribir (3 llamadas)."""
    estado = {"n": 0}

    async def chat(messages, opts):
        estado["n"] += 1
        n = estado["n"]
        if n == 1:
            return ModelReply(tool_calls=[{"name": "read_file", "arguments": {"path": src if not falla else "no-existe.txt"}}],
                              usage=dict(TOK_PLAN))
        if n == 2:
            leido = next(m["content"] for m in reversed(messages) if m.get("role") == "tool")
            return ModelReply(tool_calls=[{"name": "write_file", "arguments": {"path": dst, "content": resumen(leido)}}],
                              usage=dict(TOK_PLAN))
        return ModelReply(content="Hecho.", usage=dict(TOK_PLAN))
    eventlog.append(session, "skill_load", {"name": "use_skill", "title": SKILL}, run_id="r1")
    loop = AgentLoop(reg, chat, ctx, eventlog=eventlog, session_id=session, run_id="r1", claims_check=False, max_rounds=5)
    r = asyncio.run(loop.run([{"role": "user", "content": f"resume {src} en {dst}"}]))
    eventlog.flush()
    return r


def agente_falso(prompt: str, timeout: float):
    async def _f():
        return {"text": resumen(prompt), **TOK_AGENT}
    return _f()
