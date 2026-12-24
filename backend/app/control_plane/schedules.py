"""Ejecución y arranque de tareas programadas y canales de entrada."""

from pathlib import Path

from app.control_plane.schedule_store import Scheduler, ScheduleError, ScheduleStore


SYSTEM = ("You are running a scheduled task unattended: nobody can answer questions or approve anything. "
          "Do the task directly with what you know, in the language of the request, and be concise. "
          "If it needs live data or files you cannot access, say so briefly instead of inventing it.")


def _check_project(app, task):
    from app.memory import project_store
    from app.control_plane.coordinator import get_coordinator

    pid = task.get("project_id")
    if pid is not None and not project_store.get(pid):
        raise ScheduleError("Proyecto no disponible")
    if task.get("require_team") and not get_coordinator(app).store.project(pid)["enabled"]:
        raise ScheduleError("Coordinador de proyecto desactivado")


def build_runner(app):
    """Runner real. Sin herramientas: una llamada al modelo local, sin memoria ni red. Con `tools` (read|act): bucle de agente
    acotado, con concesión caducable para escribir (core/schedule_agent.py)."""
    from app.control_plane.schedule_agent import make_agent_runner
    agente = make_agent_runner(app)

    async def runner(task: dict) -> str:
        # R10: una tarea programada es de FONDO: cede el candado de generación a los turnos interactivos que esperan.
        from app.providers import single_model as _sm
        with _sm.background():
            return await _runner(task)

    async def _runner(task: dict) -> str:
        _check_project(app, task)
        if task.get("tools") in ("read", "act"):
            return await agente(task)
        reg = getattr(app.state, "registry", None)
        avail = list(getattr(reg, "available_models", []) or [])
        model = task.get("model") if task.get("model") in avail else None
        if not model:
            orch = getattr(reg, "orchestrator_model", None)
            model = orch if orch in avail else (avail[0] if avail else None)
        if not model:
            raise RuntimeError("no hay ningún modelo instalado")
        base = app.state.settings.ollama_base_url.rstrip("/")
        payload = {"model": model, "stream": False, "keep_alive": "10m",
                   "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task["prompt"]}],
                   "options": {"num_predict": 1500}}
        await __import__("app.providers.single_model", fromlist=["ensure_logged"]).ensure_logged(base, model, donde="tarea programada")   # un solo LLM
        from app.providers import single_model as _sm
        async with _sm.generation_slot(base, model):         # R10: sin él `background()` no tenía efecto (post directo); además serializa
            from app.providers import ollama_wire

            response = await ollama_wire.post(base, payload, 600.0)
            response.raise_for_status()
            texto = (response.json().get("message") or {}).get("content") or ""
        import re
        return re.sub(r"<think>.*?</think>", "", texto, flags=re.S).strip()
    return runner


def init_schedules(app, data_dir: Path) -> ScheduleStore:
    store = ScheduleStore(Path(data_dir) / "schedules.db")
    app.state.schedule_store = store
    def _antes_de_realinear(sched_store, now):
        """PMN-015: cuenta lo perdido (saltar o proponer UNA reanudación) ANTES de que `realign` mueva `next_run`. Solo proyectos opt-in."""
        from app.control_plane.project_coordination import continuity
        from app.control_plane.coordinator import get_coordinator
        from app.platform_support import paths
        if getattr(app.state, "coordinator", None) is None and not (paths.data_dir() / "coordinator.db").exists():
            return                                                # nadie ha usado el coordinador: no se crea nada al arrancar
        co = get_coordinator(app)
        if not (co.store.kv_get("project_schedules", {}) or {}):
            return
        continuity.catchup(co, sched_store, now)

    app.state.scheduler = Scheduler(store, build_runner(app), before_realign=_antes_de_realinear)
    return store


