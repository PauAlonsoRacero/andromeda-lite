"""Composición del coordinador para aplicaciones HTTP y tareas locales."""

import os

from app.control_plane.project_coordination.coordinator import Coordinator


def get_coordinator(app) -> Coordinator:
    """Coordinador de la app (se crea al primer uso; también lo usa el arranque del planificador)."""
    co = getattr(app.state, "coordinator", None)
    if co is None:
        from app.agent.mas_tasks import TaskRepository
        from app.platform_support import paths
        from app.control_plane.project_coordination.store import CoordinatorStore
        d = paths.data_dir()
        try:
            n = max(1, int(os.environ.get("ANDROMEDA_COORD_MAX_ACTIVE", "1")))     # Lite: UNA generación local activa
        except ValueError:
            n = 1
        co = Coordinator(CoordinatorStore(d / "coordinator.db"), TaskRepository(d / "coordinator_tasks.db", max_active=n),
                         getattr(app.state, "run_store", None), data_dir=d)
        app.state.coordinator = co
    return co


