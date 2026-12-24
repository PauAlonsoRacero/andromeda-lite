"""filters.py — AND-321: permisos y confianza como filtro PREVIO e irreversible. Solo estrechan; la recuperación solo intersecta."""
from __future__ import annotations

from dataclasses import dataclass, field

from .registry import Capability


@dataclass
class FilterPolicy:
    blocked_ids: set[str] = field(default_factory=set)         # bloqueadas por permisos
    allowed_ids: set[str] | None = None                        # lista de permitidas (usuario/proyecto); None = sin restricción
    platform: str = ""                                         # "" = no filtrar
    project: str = ""
    local_only: bool = False                                   # privacidad: excluir lo que envía datos fuera
    external_origins: set[str] = field(default_factory=set)    # orígenes que envían datos fuera
    model: str = ""


def apply(caps: list[Capability], pol: FilterPolicy) -> tuple[list[Capability], list[dict]]:
    """→ (permitidas, descartadas con motivo). Orden estable; ninguna fase posterior puede reintroducir una descartada."""
    ok, no = [], []
    for c in caps:
        why = None
        if not c.enabled:
            why = "desactivada"
        elif c.trust == "blocked":
            why = "bloqueada"
        elif c.trust != "approved":
            why = "sin aprobar"
        elif c.scan_findings:
            why = "hallazgos del escáner"
        elif c.id in pol.blocked_ids:
            why = "bloqueada por permisos"
        elif pol.allowed_ids is not None and c.id not in pol.allowed_ids:
            why = "fuera de la lista de permitidas"
        elif pol.platform and c.platforms and pol.platform not in c.platforms:
            why = f"plataforma {pol.platform} no soportada"
        elif pol.project and c.projects and pol.project not in c.projects:
            why = "otro proyecto"
        elif pol.model and c.models and pol.model not in c.models:
            why = f"modelo {pol.model} no compatible"
        elif pol.local_only and c.origin in pol.external_origins:
            why = "enviaría datos fuera (privacidad)"
        (no if why else ok).append({"id": c.id, "reason": why} if why else c)
    return ok, no  # type: ignore[return-value]


def intersect(retrieved_ids: list[str], allowed: list[Capability]) -> list[str]:
    """Defensa final: lo recuperado se cruza con lo permitido (nunca reintroduce)."""
    perm = {c.id for c in allowed}
    return [i for i in retrieved_ids if i in perm]
