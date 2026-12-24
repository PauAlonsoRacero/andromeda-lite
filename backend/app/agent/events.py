"""Bus de eventos interno (§4.4). Sin hooks de usuario aún (v1.3). En incógnito no registra ni despacha nada."""
from __future__ import annotations

import logging
from collections.abc import Callable

logger = logging.getLogger("andromeda.events")

POINTS = ("antes_de_herramienta", "despues_de_herramienta", "antes_de_compactar", "fin_de_turno")


class EventBus:
    def __init__(self, incognito: bool = False) -> None:
        self.incognito = incognito
        self._subs: dict[str, list[Callable[[dict], None]]] = {p: [] for p in POINTS}

    def subscribe(self, point: str, fn: Callable[[dict], None]) -> None:
        if point not in self._subs:
            raise ValueError(f"punto desconocido: {point}")
        self._subs[point].append(fn)

    def emit(self, point: str, **data) -> None:
        if self.incognito:
            return
        for fn in list(self._subs.get(point, ())):
            try:
                fn({"point": point, **data})
            except Exception:                                  # noqa: BLE001 — un suscriptor roto no para el turno
                logger.exception("suscriptor de %s falló", point)
