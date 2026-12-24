"""pending.py — puerta de escritura de la memoria (Fase 2.2).

Todo dato que el modelo quiere guardar en un turno que ha leído contenido EXTERNO (web, archivos, MCP) entra como «pendiente»
y solo pasa a la memoria si el usuario lo aprueba. Así una página con instrucciones escondidas no puede escribir en la memoria
(envenenamiento de memoria). Los pendientes viven en un archivo aparte, nunca se inyectan en el contexto y caducan.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path

MAX_PENDING = 50
TTL_S = 14 * 24 * 3600
_lock = threading.Lock()


class PendingStore:
    def __init__(self, data_dir: Path | str):
        self.path = Path(data_dir) / "memory_pending.json"

    def _load(self) -> list[dict]:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return [x for x in d if isinstance(x, dict)] if isinstance(d, list) else []
        except (OSError, ValueError):
            return []

    def _save(self, items: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(self.path, json.dumps(items, ensure_ascii=False, indent=1))

    def add(self, path: str, text: str, source: str, conv: str = "", origin: str = "ai") -> dict:
        with _lock:
            now = time.time()
            items = [x for x in self._load() if now - x.get("created", 0) < TTL_S]
            item = {"id": uuid.uuid4().hex[:10], "path": path, "text": " ".join(text.split())[:500], "source": source[:80],
                    "conv": conv[:128], "created": now, "origin": origin}
            items.append(item)
            self._save(items[-MAX_PENDING:])
            return item

    def list(self) -> list[dict]:
        now = time.time()
        return [x for x in self._load() if now - x.get("created", 0) < TTL_S]

    def take(self, item_id: str) -> dict | None:
        """Quita y devuelve un pendiente (para aprobarlo o rechazarlo)."""
        with _lock:
            items = self._load()
            hit = next((x for x in items if x.get("id") == item_id), None)
            if hit is None:
                return None
            self._save([x for x in items if x is not hit])
            return hit
