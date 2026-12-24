"""Persistencia de carpetas aprobadas por la persona usuaria."""

import json
import os
from pathlib import Path


# ── confianza por carpeta ──────────────────────────────────────────────────
class TrustStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _load(self) -> set[str]:
        try:
            return set(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return set()

    @staticmethod
    def _key(folder: Path | str) -> str:
        return os.path.normcase(str(Path(folder).resolve()))

    def is_trusted(self, folder: Path | str) -> bool:
        return self._key(folder) in self._load()

    def trust(self, folder: Path | str) -> None:
        s = self._load()
        s.add(self._key(folder))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(self.path, json.dumps(sorted(s)))

    def revoke(self, folder: Path | str) -> None:
        key = self._key(folder)
        inner = os.path.join(key, ".andromeda-worktrees", "")          # las copias de sus hilos heredaron la confianza: se van con ella
        s = {k for k in self._load() if k != key and not k.startswith(inner)}
        from app.platform_support.fsutil import atomic_write_json  # CORE-04
        atomic_write_json(self.path, sorted(s))
