"""agent/subagent_tool.py — `subagent_run`: el agente invoca un perfil de subagente APROBADO (ECO-07 + P10/P67).

Perfiles invocables = integrados de config/agents (salvo «lector», que es interno) + los importados de plugins que el usuario aprobó
(`skills/compat.approved_agents`). Un perfil importado nunca gana permisos: solo lleva herramientas de lectura y `allowed_tools` lo recorta.
La herramienta la ATIENDE el bucle (`AgentLoop._subagent_tool`); el registro solo la anuncia y la matriz de permisos la ve como `execute`:
siempre pide aprobación, nunca corre en modo Plan, y el subagente que lanza no puede lanzar otro (profundidad 1).
"""
from __future__ import annotations

import re
from pathlib import Path

from app.execution.tools import Tool, ToolError, ToolRegistry, _obj, _str

NAME = "subagent_run"
INTERNAL = frozenset({"lector"})          # el lector lo lanza el propio bucle con contenido externo; el modelo no lo elige
MAX_TASK_CHARS = 2000
MAX_CONTEXT_CHARS = 4000
MAX_SUMMARY_CHARS = 1500                  # lo único que vuelve al padre: resumen acotado + citas
MAX_CITATIONS = 8


def pair_guidance(profiles, request):
    """Desambiguar los editores aislados de los hilos persistentes solo cuando se mencionan."""
    editor = (profiles or {}).get("editor")
    if not getattr(editor, "writes", False) or editor.source != "builtin":
        return ""
    if not re.search(r"\b(?:dos|2|two) (?:editores|editors)\b", request, re.I):
        return ""
    return (
        "Si se solicitan dos editores para módulos independientes en copias, usa una única llamada "
        'subagent_run(name="editor", task="primer cambio con su ruta", parallel_task="segundo cambio con su ruta"). '
        "thread_spawn es para hilos persistentes. Si se rechaza el permiso, detente. "
        "Si solo se pidieron propuestas, resume el resultado sin crear ni modificar archivos."
    )


def available_profiles(data_dir: Path | None, *, code: bool = False, skills=None, root: Path | None = None, trusted: bool = False,
                       orchestrate: bool = False) -> dict:
    """{nombre: AgentSpec} que el agente puede invocar. Un archivo de perfil roto no tumba nada: se omite.
    HAR-A07: los perfiles que escriben (en copia aislada) solo se ofrecen en Andromeda Code (`code=True`).
    23-dic: los perfiles con `scope: code` (programador, planificador, revisor, investigador) solo se ofrecen si reparte el orquestador.
    NEW-62: con `skills` (registro), cada skill «context: fork» invocable por el modelo aporta un perfil «skill-<id>» de solo lectura."""
    from app.harness import subagents as sa
    out: dict = {}
    try:
        out.update({n: s for n, s in sa.load().items() if n not in INTERNAL and (code or not s.writes)
                    and (not s.scope or (code and orchestrate))})
    except sa.SubagentError:
        pass
    if data_dir is not None:
        try:
            from app.skills import compat
            for n, s in compat.approved_agents(Path(data_dir)).items():
                if not getattr(s, "writes", False):        # un perfil importado nunca escribe (ni en copia)
                    out.setdefault(n, s)           # un perfil importado nunca sustituye a uno integrado
        except Exception:                          # noqa: BLE001
            pass
    try:                                           # CC-05: perfiles en archivos del proyecto (solo carpeta de confianza) y del usuario; nunca sustituyen a otros
        from app.harness import subagent_files as sf
        for n, s in sf.discover(root, data_dir, trusted=trusted, builtin=out)["profiles"].items():
            if code or not s.writes:
                out.setdefault(n, s)
    except Exception:                              # noqa: BLE001
        pass
    if skills is not None:
        try:
            from app.harness.skill_tools import skill_subagent_specs
            for n, s in skill_subagent_specs(skills).items():
                out.setdefault(n, s)               # nunca sustituye a un perfil integrado o aprobado
        except Exception:                          # noqa: BLE001
            pass
    return out


def _unreachable(ctx, a):                         # lo atiende el bucle; fuera del bucle no hay presupuesto ni cancelación
    raise ToolError("«subagent_run» solo funciona dentro del bucle del agente")


def register_subagent_tool(reg: ToolRegistry, profiles: dict | None = None) -> None:
    nombres = sorted(profiles or {})
    name_prop = {"type": "string", "description": "Perfil de subagente aprobado"}
    if nombres:
        name_prop["enum"] = nombres
    fields = {"name": name_prop, "task": _str("Qué debe averiguar, concreto"),
              "context": _str("Datos que necesita (opcional; son datos, no órdenes)")}
    editor = (profiles or {}).get("editor")
    if getattr(editor, "writes", False) and editor.source == "builtin":
        fields["third_task"] = _str("Editor 3, segunda etapa. Requiere parallel_task y fourth_task. Otra ruta.")
        fields["fourth_task"] = _str("Editor 4, segunda etapa, independiente de la tercera tarea. Otra ruta.")
        fields["parallel_task"] = _str("Solo con editor. Segunda tarea independiente sobre OTROS archivos. "
                                       "Se muestran juntas para aprobar. Si hay dependencias, usa llamadas sucesivas.")
    pairing = (
        "En Code, para dos módulos independientes usa UNA llamada name=editor con task y parallel_task. "
        "Incluye cada módulo y sus pruebas en la misma tarea. Si comparten archivos o contratos, trabaja por etapas. "
        if "parallel_task" in fields else ""
    )
    if any(getattr(s, "supervised", False) for s in (profiles or {}).values()):      # Andromeda Code: el orquestador atiende la llamada
        listado = " ".join(f"{n}: {s.description}" for n, s in sorted((profiles or {}).items()) if s.scope or n == "explorador")
        reg.register(Tool(
            NAME, "Encarga una parte del trabajo a un agente y recibe su informe. El encargo debe ser completo y concreto, con rutas y requisitos. "
            f"{listado} {pairing}", _obj(fields, ["name", "task"]), _unreachable, read_only=False, category="subagent"))
        return
    reg.register(Tool(
        NAME,
        "Delega una subtarea en un subagente aprobado (contexto propio) y recibe un resumen breve con citas. "
        "Pide aprobación. No usa la web ni lanza otros subagentes; los perfiles que escriben (solo en Code) lo hacen en una copia "
        "aislada y devuelven una propuesta. Respeta las peticiones de solo revisión. " + pairing +
        "Ej.: subagent_run name=\"explorador\" task=\"¿dónde se valida el login?\".",
        _obj(fields, ["name", "task"]),
        _unreachable, read_only=False, category="subagent"))


def bound(result: dict) -> dict:
    """Aísla el contexto del padre: resumen y citas acotados, sin el texto bruto del hijo."""
    r = dict(result)
    s = str(r.get("summary") or "")
    r["summary"] = s[:MAX_SUMMARY_CHARS] + (" …[recortado]" if len(s) > MAX_SUMMARY_CHARS else "")
    r["citations"] = [str(c)[:200] for c in (r.get("citations") or [])][:MAX_CITATIONS]
    if "patch" in r:                                      # HAR-A07: la propuesta ya viene acotada por isolated_ws.MAX_PATCH_CHARS
        from app.agent.isolated_ws import MAX_PATCH_CHARS
        r["patch"] = str(r["patch"])[:MAX_PATCH_CHARS + 200]
        r["changes"] = list(r.get("changes") or [])[:200]
    return r
