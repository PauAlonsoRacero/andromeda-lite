"""code_settings.py — aplica a una tarea de Andromeda Code los ajustes por capas de su carpeta (agent/settings_layers.py)."""
from __future__ import annotations

import logging
from pathlib import Path

from app.agent import settings_layers as layers

log = logging.getLogger("andromeda.settings")


def user_default_mode(data_dir: Path) -> str | None:
    """`permissions.defaultMode` de los ajustes de la persona (nunca de un archivo del proyecto)."""
    from app.control_plane.permission_modes import INTERFACE
    mode = layers.resolve(None, data_dir, trusted=False)["effective"].get("permissions.defaultMode")
    return mode if mode in INTERFACE else None


def for_folder(data_dir: Path, folder_id: str, fallback: Path, trust) -> dict:
    """Ajustes de la carpeta de la persona. Un hilo que trabaja en su copia sigue sujeto a los de la carpeta original."""
    from app.code.folders import FolderRegistry
    try:
        root = FolderRegistry(data_dir).resolve(folder_id)
    except Exception:                                  # noqa: BLE001 — carpeta quitada a mitad: la de trabajo
        root = Path(fallback)
    return layers.resolve(root, data_dir, trusted=trust.is_trusted(root))


def rules(res: dict) -> list:
    return layers.parsed_rules(res)


def cap_rounds(res: dict, rounds: int) -> int:
    limit = res["effective"].get("limits.max_rounds")
    return min(rounds, limit) if isinstance(limit, int) and limit > 0 else rounds


def edit_checks(res: dict):
    from app.execution.leftovers import guarded_argv
    from app.harness.edit_checks import EditChecks
    commands, mine = layers.checks(res, "checks.after_edit")
    return EditChecks(commands, mine, guarded_argv) if commands else None


def stop_check(res: dict, cwd: Path, body: dict):
    """La comprobación que debe pasar para cerrar la tarea. La que la persona escribe en la petición manda sobre la de los ajustes."""
    commands, mine = layers.checks(res, "checks.stop")
    if not commands or str(body.get("verify_command") or "").strip():
        return None
    from app.agent.done_gate import retries_from
    from app.agent.verify_step import Verifier
    from app.execution.leftovers import guarded_argv
    return Verifier(commands[0], cwd, guarded_argv, from_user=mine, max_retries=retries_from(body))
