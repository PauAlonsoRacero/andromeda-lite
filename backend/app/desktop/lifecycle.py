"""lifecycle.py — PMN-020: política de cerrar ventana / salir con trabajos activos.

Decide, no ejecuta. Reglas:
  · Con trabajo vivo (jobs o aprobaciones pendientes) cerrar/salir PREGUNTA, salvo bandeja opt-in con indicador visible.
  · Cerrar NUNCA concede ni resuelve una aprobación pendiente (`approvals_changed` siempre False) y no marca jobs vivos como
    terminados: «checkpoint_and_quit» pide guardar punto de control y declara el estado `interrupted`.
  · Solo se paran procesos PROPIOS (`select_stoppable`): ni un Ollama preexistente ni procesos ajenos.
  · Sin trabajo: se conserva el comportamiento actual (cerrar = salir). La permanencia en bandeja/Dock es opt-in y visible.
NO probado: Cmd+Q / Alt+F4 / evento `closing` de pywebview en SO reales. (pywebview 6.2.1: `window.events.closing` es
cancelable; no hay API de bandeja ni de recepción de segunda instancia → ver tray_supported.)
"""
from __future__ import annotations

from dataclasses import dataclass, field

EVENTS = ("window_close", "quit")
CHOICES = ("keep_open", "checkpoint_and_quit", "cancel_and_quit")


@dataclass(frozen=True)
class CloseDecision:
    action: str                       # quit | prompt | hide_to_tray | keep_open
    choices: tuple[str, ...] = ()
    jobs: int = 0
    approvals_pending: int = 0
    approvals_changed: bool = False   # invariante: cerrar no toca aprobaciones
    visible_indicator: bool = False   # la permanencia en segundo plano siempre se ve


def tray_supported(platform: str, adapter_present: bool = False) -> bool:
    """pywebview 6.2.1 no trae bandeja: solo hay soporte si un adaptador real la aporta (ninguno hoy)."""
    return bool(adapter_present)


def decide(event: str, *, platform: str, active_jobs: int = 0, approvals_pending: int = 0,
           tray_enabled: bool = False, tray_available: bool = False) -> CloseDecision:
    if event not in EVENTS:
        return CloseDecision("keep_open", jobs=active_jobs, approvals_pending=approvals_pending)
    jobs, appr = max(0, int(active_jobs)), max(0, int(approvals_pending))
    busy = jobs > 0 or appr > 0
    if not busy:
        return CloseDecision("quit")
    # Cerrar la ventana (no salir) puede ocultar a la bandeja solo si el usuario lo activó Y existe y se ve.
    if event == "window_close" and tray_enabled and tray_available:
        return CloseDecision("hide_to_tray", jobs=jobs, approvals_pending=appr, visible_indicator=True)
    return CloseDecision("prompt", CHOICES, jobs, appr)


@dataclass(frozen=True)
class CloseOutcome:
    steps: tuple[str, ...]
    job_state: str = ""               # estado que se declara a los jobs interrumpidos


def apply_choice(choice: str) -> CloseOutcome:
    if choice == "keep_open":
        return CloseOutcome(())
    if choice == "checkpoint_and_quit":
        return CloseOutcome(("checkpoint_jobs", "stop_own_children", "release_ports_and_locks", "exit"), "interrupted")
    if choice == "cancel_and_quit":
        return CloseOutcome(("cancel_jobs", "stop_own_children", "release_ports_and_locks", "exit"), "cancelled")
    return CloseOutcome(())           # opción desconocida: no se hace nada (falla cerrado)


def select_stoppable(pids: list[int], owned: set[int]) -> list[int]:
    """Solo procesos que Andromeda lanzó (registrados en `owned`); nunca un Ollama preexistente."""
    return [p for p in pids if p in owned]
