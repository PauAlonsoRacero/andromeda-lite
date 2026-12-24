"""sysinfo.py — herramienta current_time: la hora y la fecha reales del equipo (los modelos no tienen reloj)."""
from __future__ import annotations

from datetime import datetime

from app.agent.base_prompt import today_line
from app.execution.tools import Tool, ToolContext, ToolRegistry, _obj


def _current_time(ctx: ToolContext, a: dict) -> str:
    now = datetime.now().astimezone()
    return f"{today_line(now)} {now:%H:%M:%S} (zona horaria {now.tzname()}, UTC{now:%z})"


def register_sysinfo_tools(reg: ToolRegistry) -> None:
    reg.register(Tool("current_time", "Devuelve la fecha y la hora actuales del equipo del usuario. Úsala cuando pregunten qué hora o qué día es, o para situar algo en el tiempo.",
                      _obj({}, []), _current_time, read_only=True))
