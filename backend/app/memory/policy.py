"""memory/policy.py — PMN-006: cuatro ejes independientes de memoria, evaluados en el SERVIDOR en cada turno.

  · history: la conversación se conserva (historial) · search: se pueden consultar conversaciones pasadas
  · read: la memoria (perfil, recuerdos, wiki) entra en el contexto y en memory_read/search
  · write: se captura memoria (extracción tras el turno, órdenes «recuerda/olvida», memory_write/edit/forget)

Presets: normal · history_no_memory (historial sin memoria) · read_only (memoria de solo lectura) · temporary (incógnito).
`incognito=True` siempre gana (= temporary). Un valor desconocido FALLA CERRADO a history_no_memory (jamás abre memoria).
Pausar la revisión diferida (`memory/review.py`) es otro control: NO apaga la captura. Esta política no concede permisos de
herramientas, red ni archivos; solo decide qué memoria se lee o se escribe. No se reinterpretan turnos pasados.
"""
from __future__ import annotations

from dataclasses import dataclass

PRESETS = {
    "normal":            dict(history=True,  search=True,  read=True,  write=True),
    "history_no_memory": dict(history=True,  search=True,  read=False, write=False),
    "read_only":         dict(history=True,  search=True,  read=True,  write=False),
    "temporary":         dict(history=False, search=False, read=False, write=False),
}
LABELS = {"normal": "Memoria activa", "history_no_memory": "Historial sin memoria", "read_only": "Memoria de solo lectura",
          "temporary": "Temporal (incógnito)"}


@dataclass(frozen=True)
class MemoryPolicy:
    mode: str
    history: bool
    search: bool
    read: bool
    write: bool

    def as_dict(self) -> dict:
        return {"mode": self.mode, "history": self.history, "search": self.search, "read": self.read, "write": self.write}

    def chip(self) -> dict:
        """Estado efectivo para el chip de la interfaz: qué se conserva y de qué fuentes lee."""
        fuentes = (["perfil", "recuerdos"] if self.read else []) + (["conversaciones pasadas"] if self.search else [])
        return {**self.as_dict(), "label": LABELS.get(self.mode, self.mode), "sources": fuentes}


def resolve(mode: str | None, incognito: bool = False, *, memory_write_enabled: bool | None = None) -> MemoryPolicy:
    if incognito:
        m = "temporary"
    elif mode in (None, ""):
        m = "normal"
    elif mode in PRESETS:
        m = mode
    else:
        m = "history_no_memory"                     # desconocido: falla cerrado
    d = dict(PRESETS[m])
    if memory_write_enabled is False:               # interruptor histórico enable_memory_write del modo agente
        d["write"] = False
    return MemoryPolicy(m, **d)


def from_request(req) -> MemoryPolicy:
    """Acepta el ChatRequest (atributos) o el cuerpo del agente (dict)."""
    g = (lambda k, dflt=None: req.get(k, dflt)) if isinstance(req, dict) else (lambda k, dflt=None: getattr(req, k, dflt))
    mw = g("enable_memory_write", None)
    return resolve(g("memory_mode"), bool(g("incognito", False)), memory_write_enabled=(False if mw is False else None))
