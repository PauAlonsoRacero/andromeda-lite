"""agent/mas_plan.py — MAS-08: plan de equipo con aprobación HUMANA del alcance (reutiliza agent/plan_approval).

El plan declara alcance (rutas, herramientas, efectos externos). La aprobación solo la registra un humano por un canal de interfaz
(`approved_by="human"`, `via` ui|api); un agente, un mensaje o un resultado de herramienta no aprueban. Editar el plan cambia la huella ⇒
hay que aprobar de nuevo. `authorize` compara cada acción con el alcance aprobado: lo externo exige SU aprobación específica (ligada a
destino y contenido), y la aprobación del lead no se transforma en consentimiento externo de un worker.
Límite: el proceso no puede autenticar al humano; la garantía es que ninguna herramienta del agente expone `approve_scope`.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.agent.plan_approval import PlanApprovals

HUMAN_CHANNELS = ("ui", "api")


class ScopeError(Exception):
    pass


def _is_commitment(tool: str) -> bool:
    """NEW-42: misma clasificación que el pipeline (lista manual > conocida > nombre). Sin almacén se clasifica sin la lista manual."""
    from app.security import commitments
    try:
        manual = commitments.store().manual()
    except Exception:                                              # noqa: BLE001
        manual = {}
    return bool(commitments.classify(tool, manual=manual))


def canonical(plan: dict) -> str:
    keep = {"steps": [{"id": s["id"], "paths": sorted(map(str, s.get("paths", []))), "tools": sorted(map(str, s.get("tools", []))),
                       "external": sorted(map(str, s.get("external", [])))} for s in plan.get("steps", [])]}
    return json.dumps(keep, sort_keys=True, ensure_ascii=False)


def _inside(path: str, allowed: list[str]) -> bool:
    p = str(path).replace("\\", "/").strip("/")
    if ".." in p.split("/") or str(path).startswith(("/", "~")):
        return False
    return any(p == a.strip("/") or p.startswith(a.strip("/") + "/") for a in allowed)


class ScopeApprovals:
    def __init__(self, log: str | Path | None = None) -> None:
        self._plans = PlanApprovals(log)
        self._external: dict[tuple[str, str], str] = {}        # (conv, huella de la acción) → quién la aprobó

    def approve_scope(self, conv: str, plan: dict, *, approved_by: str, via: str) -> str:
        if approved_by != "human" or via not in HUMAN_CHANNELS:
            raise ScopeError("el alcance solo lo aprueba una persona desde la interfaz (no un agente, mensaje o herramienta)")
        if not plan.get("steps"):
            raise ScopeError("plan vacío")
        text = canonical(plan)
        return self._plans.decide(conv, "approve", text, text)["fp"]

    def is_approved(self, conv: str, plan: dict) -> bool:
        text = canonical(plan)
        from app.agent.plan_approval import fingerprint
        return self._plans.is_approved(conv, text, fingerprint(text))

    def approve_external(self, conv: str, effect: dict, *, approved_by: str, via: str) -> str:
        if approved_by != "human" or via not in HUMAN_CHANNELS:
            raise ScopeError("un efecto externo solo lo aprueba una persona desde la interfaz")
        fp = self._effect_fp(effect)
        self._external[(conv, fp)] = approved_by
        return fp

    @staticmethod
    def _effect_fp(effect: dict) -> str:
        return hashlib.sha256(json.dumps(effect, sort_keys=True, default=str).encode()).hexdigest()[:16]

    def authorize(self, conv: str, plan: dict, step_id: str, *, tool: str, path: str | None = None, external: dict | None = None) -> tuple[bool, str]:
        """(permitido, motivo). Cierra en fallo: plan no aprobado, paso/herramienta/ruta fuera de alcance, o efecto externo sin aprobación propia."""
        if not self.is_approved(conv, plan):
            return False, "el plan no está aprobado por una persona (o cambió desde que se aprobó)"
        step = next((s for s in plan["steps"] if s.get("id") == step_id), None)
        if step is None:
            return False, "paso fuera del plan aprobado"
        if tool not in step.get("tools", []):
            return False, f"herramienta «{tool}» fuera del alcance aprobado"
        if path is not None and not _inside(path, list(step.get("paths", []))):
            return False, f"ruta «{str(path)[:80]}» fuera del alcance aprobado"
        if external is None and _is_commitment(tool):               # NEW-42: un compromiso con terceros nunca va solo con el plan
            return False, f"«{tool}» es un compromiso con terceros: necesita su aprobación humana específica (texto, destinatario, importe)"
        if external is not None:
            if (conv, self._effect_fp(external)) not in self._external:
                return False, "efecto externo sin aprobación humana específica (la aprobación del plan o del lead no lo cubre)"
        return True, "ok"
