"""core/audit.py — registro de auditoría solo-añadir con hash encadenado (P6 · P37.6).

Cada línea JSON lleva `prev` (hash de la anterior) y `h` = sha256(prev + entrada). `verify()` detecta ediciones, borrados y
reordenaciones. Nunca guarda argumentos ni resultados en claro: solo su hash y tamaños.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path


class AuditLog:
    def __init__(self, data_dir: Path | str, name: str = "mcp_audit.jsonl"):
        self.path = Path(data_dir) / name
        self._lock = threading.Lock()

    def _last_hash(self) -> str:
        try:
            with self.path.open("rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 4096))
                lines = f.read().splitlines()
            return json.loads(lines[-1])["h"] if lines else "0" * 64
        except (OSError, ValueError, KeyError, IndexError):
            return "0" * 64

    def record(self, server_id: str, tool: str, arguments: dict, ms: float, ok: bool, nbytes: int, **extra) -> dict:
        args_hash = hashlib.sha256(json.dumps(arguments or {}, sort_keys=True, default=str).encode()).hexdigest()
        with self._lock:
            prev = self._last_hash()
            entry = {"ts": round(time.time(), 3), "server": server_id, "tool": tool, "args_sha256": args_hash,
                     "ms": round(ms, 1), "ok": bool(ok), "bytes": int(nbytes), **extra, "prev": prev}
            entry["h"] = hashlib.sha256((prev + json.dumps(entry, sort_keys=True)).encode()).hexdigest()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            nuevo = not self.path.exists()
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, sort_keys=True) + "\n")
            if nuevo:
                try:
                    os.chmod(self.path, 0o600)
                except OSError:
                    pass
        return entry

    def verify(self) -> tuple[bool, int]:
        """(íntegro, nº de entradas). Falla si se editó, borró o reordenó una línea."""
        prev = "0" * 64
        n = 0
        try:
            with self.path.open(encoding="utf-8") as f:           # DBG-044: línea a línea, sin cargar todo el archivo
                for linea in f:
                    if not linea.strip():
                        continue
                    e = json.loads(linea)
                    h = e.pop("h")
                    if e.get("prev") != prev or hashlib.sha256((prev + json.dumps(e, sort_keys=True)).encode()).hexdigest() != h:
                        return False, n
                    prev, n = h, n + 1
            return True, n
        except FileNotFoundError:
            return True, 0
        except (OSError, ValueError, KeyError):
            return False, n
