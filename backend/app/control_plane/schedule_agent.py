"""Tareas programadas CON herramientas (1.3): concesión con caducidad.

Nadie está mirando cuando una tarea se ejecuta, así que NO hay diálogo de aprobación. En su lugar el usuario concede, por
adelantado y por tiempo limitado, que la tarea pueda escribir en el proyecto:

  · tools="none"  → una sola llamada al modelo, sin herramientas (comportamiento de siempre).
  · tools="read"  → herramientas de solo lectura (archivos, documentos). No hay nada que conceder.
  · tools="act"   → además puede crear/editar archivos del proyecto, pero SOLO mientras la concesión (`grant_until`) esté
                    vigente. Sin concesión, o caducada, la tarea sigue en solo lectura y lo dice.

Siempre, además: sin run_command, sin web, sin memoria; lo que normalmente «pregunta» (borrar, sobrescribir, salir del
proyecto, mover/editar existentes) se deniega en vez de preguntar; límite de rondas y de tiempo; punto de control para
deshacer; cualquier edición de la tarea (prompt, herramientas) revoca la concesión.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from app.agent.permissions import Decision, PermissionEngine

TOOL_LEVELS = ("none", "read", "act")
MAX_GRANT_MIN = 24 * 60
MIN_GRANT_MIN = 5
MAX_ROUNDS = 6
MAX_SECONDS = 240.0
# con concesión solo se permiten estas herramientas con efectos; el resto («delete», «move»…) se deniega
ACT_ALLOWED = ("write_file", "edit_file", "copy")


def grant_active(task: dict, now: datetime) -> bool:
    gu = task.get("grant_until")
    if task.get("tools") != "act" or not gu:
        return False
    try:
        return now < datetime.fromisoformat(gu)
    except ValueError:
        return False


class GrantEngine(PermissionEngine):
    """Permisos sin preguntar: las acciones con efectos solo valen mientras la concesión esté vigente."""

    def __init__(self, registry, workspace, *, grant_until: datetime | None, clock: Callable[[], datetime] = datetime.now):
        super().__init__(registry, workspace, mode="accept_edits")
        self.grant_until, self.clock = grant_until, clock
        self.denied: list[str] = []

    def decide(self, name: str, args: dict) -> Decision:
        tool = self.registry.get(name)
        if tool is None:
            return Decision("deny", f"herramienta desconocida: {name}")
        if not tool.read_only:
            if self.grant_until is None or self.clock() >= self.grant_until:
                self.denied.append(name)
                return Decision("deny", "la concesión de la tarea ha caducado o no existe: solo lectura")
            if name not in ACT_ALLOWED:
                self.denied.append(name)
                return Decision("deny", "una tarea desatendida no puede hacer esto")
        d = super().decide(name, args)
        if d.action == "ask":                                   # nadie puede aprobar
            self.denied.append(name)
            return Decision("deny", f"requeriría aprobación y no hay nadie: {d.reason}")
        return d


async def _never(_req) -> bool:
    return False


def make_agent_runner(app, *, clock: Callable[[], datetime] = datetime.now):
    """Runner de tareas con herramientas. Devuelve el texto final (+ aviso de lo denegado/checkpoint)."""
    from app.agent.events import EventBus
    from app.providers.tool_capabilities import model_capabilities
    from app.agent.loop import AgentLoop
    from app.agent.ollama_chat import make_chat
    from app.agent.plan import PlanStore
    from app.control_plane.tool_registry import build_registry
    from app.execution.tools import ToolContext
    from app.core.workspace import Workspace, get_workspace_root

    async def runner(task: dict, model: str | None = None) -> str:
        level = task.get("tools")
        reg = getattr(app.state, "registry", None)
        avail = list(getattr(reg, "available_models", []) or [])
        model = model or (task.get("model") if task.get("model") in avail else None)
        if not model:
            orch = getattr(reg, "orchestrator_model", None)
            model = orch if orch in avail else (avail[0] if avail else None)
        if not model:
            raise RuntimeError("no hay ningún modelo instalado")
        ws = Workspace(root=get_workspace_root())
        now = clock()
        active = grant_active(task, now)
        lease = None
        if level == "act" and active:                      # ACC-03 / D5: escribe → reserva su carpeta; si está ocupada, FolderBusy (se salta)
            from app.execution.folder_lease import manager_for
            from app.platform_support import paths
            lease = manager_for(paths.data_dir()).acquire(ws.root, job_id=f"sched-{task['id']}", mode="accept_edits",
                                                          origin="schedule", conv=f"sched-{task['id']}", title=str(task.get("title") or ""))
        try:
            return await _run(task, model, level, ws, now, active)
        finally:
            if lease is not None:
                lease.release("schedule_end")

    async def _run(task: dict, model: str, level, ws, now, active) -> str:
        cp = None
        if level == "act" and active and ws.versions is not None:
            cp = ws.versions.begin(f"sched-{task['id']}", "job", "tarea programada")
            ws.checkpoint = cp
        registry = build_registry(run_command=False, web=False, documents=True, memory=False, cli=False)
        ctx = ToolContext(workspace=ws, chat_store=None,
                          extra={"incognito": False, "plan_store": PlanStore(None), "conv_id": f"sched-{task['id']}"})
        if level == "act":
            until = datetime.fromisoformat(task["grant_until"]) if task.get("grant_until") else None
            engine = GrantEngine(registry, ws, grant_until=until, clock=clock)
        else:
            engine = PermissionEngine(registry, ws, mode="plan")
            engine.denied = []
        base = app.state.settings.ollama_base_url.rstrip("/")
        chat = make_chat(base, model, options={"num_ctx": 8192}, timeout=180.0)
        caps = await model_capabilities(base, model)
        sistema = ("Estás ejecutando una tarea programada SIN supervisión: nadie puede responder ni aprobar nada. "
                   "Haz la tarea directamente y resume el resultado en pocas líneas. Si una herramienta se deniega, no insistas: "
                   "dilo en el resumen.")
        loop = AgentLoop(registry, chat, ctx, tool_mode=caps.tool_mode, mode="act" if level == "act" else "plan",
                         max_rounds=MAX_ROUNDS, engine=engine, approver=_never, bus=EventBus(incognito=False),
                         num_ctx=8192, model=model, conv_id=f"sched-{task['id']}",
                         max_seconds=MAX_SECONDS)
        res = await loop.run([{"role": "system", "content": sistema}, {"role": "user", "content": task["prompt"]}])
        texto = (res.text or "").strip()
        notas = []
        if level == "act" and not active:
            notas.append("Sin concesión vigente: la tarea se ejecutó solo en lectura.")
        den = sorted(set(getattr(engine, "denied", [])))
        if den:
            notas.append("Acciones denegadas: " + ", ".join(den) + ".")
        if cp is not None:
            notas.append(f"Punto de control #{cp} (se puede deshacer).")
        return (texto + ("\n\n— " + " ".join(notas) if notas else "")).strip()
    return runner
