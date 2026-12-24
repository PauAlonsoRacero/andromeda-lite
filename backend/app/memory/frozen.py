"""frozen.py — memoria congelada por sesión (Fase 2.1, patrón Hermes).

El núcleo y el índice de memoria se leen UNA vez al abrir la conversación y se reutilizan tal cual en todos los turnos, y se colocan
al INICIO del contexto: así el prefijo del prompt es idéntico byte a byte y la caché de prefijo del motor no se invalida (los modelos
híbridos reprocesan todo si cambia el comienzo). Una escritura en la memoria se guarda al instante pero se inyecta en la SIGUIENTE
conversación. El texto es determinista: orden estable, sin fechas ni contadores. Incógnito: sin núcleo (lo decide quien llama).
"""
from __future__ import annotations

import threading
from collections import OrderedDict

from app.memory.index import build_core, build_index

MAX_SESSIONS = 200


class FrozenMemory:
    def __init__(self, max_sessions: int = MAX_SESSIONS) -> None:
        self._snap: OrderedDict[str, tuple[str, ...]] = OrderedDict()
        self._excl: dict[str, set[str]] = {}            # conversación → «core:<clave>» / «file:<sección/archivo>» que NO se inyectan
        self._lock = threading.Lock()
        self.max = max_sessions

    def get(self, conv_id: str, profile) -> tuple[str, ...]:
        """Capas de sistema de memoria (núcleo, índice) congeladas para esta conversación. Cada capa no vacía es un elemento."""
        with self._lock:
            if conv_id in self._snap:
                self._snap.move_to_end(conv_id)
                return self._snap[conv_id]
            ex = self._excl.get(conv_id) or set()
            capas = tuple(x for x in (build_core(profile, ex), build_index(profile, stable=True, exclude=ex)) if x)
            self._snap[conv_id] = capas
            while len(self._snap) > self.max:
                self._snap.popitem(last=False)
            return capas

    def forget(self, conv_id: str) -> None:
        with self._lock:
            self._snap.pop(conv_id, None)

    def exclude(self, conv_id: str, item: str, on: bool = True) -> None:
        """«No usar en este chat»: el cambio se aplica YA (el usuario lo pidió; rehace el prefijo una vez)."""
        with self._lock:
            s = self._excl.setdefault(conv_id, set())
            (s.add if on else s.discard)(item)
            self._snap.pop(conv_id, None)

    def excluded(self, conv_id: str) -> list[str]:
        return sorted(self._excl.get(conv_id) or ())

    def injected(self, conv_id: str, profile) -> dict:
        """Lista exacta de lo que entra en el contexto de esta conversación (con su origen), para el panel de memoria."""
        capas = self.get(conv_id, profile)
        data = profile.get() if profile is not None else {"facts": {}, "origin": {}}
        origin = data.get("origin", {})
        core = [{"id": f"core:{k}", "text": data["facts"][k], "origin": origin.get(k, "user")}
                for k in (profile.get_core() if profile is not None and hasattr(profile, "get_core") else []) if k in data["facts"]]
        ex = set(self.excluded(conv_id))
        return {"layers": list(capas), "core": core, "excluded": sorted(ex),
                "chars": sum(len(c) for c in capas)}

    def clear(self) -> None:
        with self._lock:
            self._snap.clear()


_GLOBAL = FrozenMemory()


def frozen_memory() -> FrozenMemory:
    return _GLOBAL
