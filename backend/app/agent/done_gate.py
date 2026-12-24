"""done_gate.py — puerta de cierre del turno (CC-01, maestro artefactos/CC).

El bucle ya ejecuta `verify_step.Verifier` al dar la respuesta final si hubo ediciones y la persona activó «verificar al terminar».
Esta capa añade lo que faltaba:
  · reintentos configurables (`verify_retries` en la petición o `ANDROMEDA_VERIFY_RETRIES`; 0..5, por defecto `MAX_RETRIES`);
  · un ESTADO de cierre explícito, que no se mezcla: `verified` | `partial` (parcial: la comprobación sigue fallando; se muestra su salida real)
    | `unverified` (no se pudo ejecutar, o el proyecto declara `verify:` y la verificación automática está apagada) | `skipped`;
  · cuando se agotan las rondas del bucle con un reintento pendiente ya NO se calla: queda `partial` con la salida.
Nada de esto concede permisos: el comando se clasifica igual que antes (`verify_step.classify`) y un `verify:` de archivo no se ejecuta
si la verificación automática no la activó la persona.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from app.agent.verify_step import MAX_RETRIES, VerifyOutcome

MAX_RETRIES_CAP = 5
STATES = ("verified", "partial", "unverified", "skipped")


def retries_from(body: dict | None = None) -> int:
    """Reintentos tras un fallo (0..5). Petición > entorno > MAX_RETRIES. Valores raros → por defecto."""
    raw = (body or {}).get("verify_retries")
    if raw in (None, ""):
        raw = os.environ.get("ANDROMEDA_VERIFY_RETRIES")
    try:
        n = int(raw)                                  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return MAX_RETRIES
    return max(0, min(n, MAX_RETRIES_CAP))


def state_of(out: VerifyOutcome) -> str:
    return {"verified": "verified", "failed": "partial", "assumed": "unverified"}.get(out.status, "skipped")


@dataclass
class GateDecision:
    state: str
    footer: str = ""
    retry: str = ""
    output: str = ""
    attempts: int = 0


def settle(out: VerifyOutcome, *, can_retry: bool) -> GateDecision:
    """Convierte el resultado del verificador en decisión de cierre. `can_retry`: queda al menos una ronda del bucle."""
    st = state_of(out)
    if out.retry and can_retry:
        return GateDecision("partial", retry=out.retry, output=out.detail, attempts=out.attempts)
    footer = out.footer
    if out.retry and not can_retry:                   # antes: silencio. Ahora: parcial, con lo último que dijo la comprobación
        tail = (out.detail or "").strip()[-600:]
        footer = ("✘ No pude: la comprobación sigue fallando y no quedan rondas para corregir"
                  + (f" (intento {out.attempts}).\n```\n{tail}\n```" if tail else "."))
    if st == "partial":
        footer += "\nEstado: parcial — el cambio NO está verificado."
    elif st == "unverified":
        footer += "\nEstado: sin verificar."
    return GateDecision(st, footer=footer.strip(), output=out.detail, attempts=out.attempts)


def declared_but_not_run(command: str) -> GateDecision:
    """El proyecto declara `verify:` pero la verificación automática está apagada: se dice, no se ejecuta (el comando es de un tercero)."""
    shown = (command or "").strip()[:120]
    return GateDecision("unverified", footer=(f"⚠ Sin verificar: el proyecto declara `verify: {shown}` y la verificación automática "
                                              "está desactivada; los cambios no se han comprobado.\nEstado: sin verificar."))


def stopped_before_verify() -> GateDecision:
    """El bucle paró por un límite (rondas, tokens, tiempo, repetición) con ediciones y sin haber verificado: no es «terminado»."""
    return GateDecision("unverified", footer=("⚠ Sin verificar: la tarea se detuvo por un límite antes de comprobar los cambios.\n"
                                              "Estado: sin verificar."))
