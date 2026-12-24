"""audit_chain.py — auditoría encadenada hash + HMAC (5.4, P2).

Cada registro incluye el hash del anterior y un HMAC con una clave local (0600, en el directorio de datos): editar, borrar o reordenar
un registro rompe la cadena y `verify()` dice DÓNDE. Límite honesto: quien tenga la clave Y el archivo puede reescribir toda la cadena;
esto detecta manipulación accidental o parcial, no a un administrador local. Solo metadatos (acción, objetivo, resultado), nunca contenido.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

GENESIS = "0" * 64
_TAILS: dict[str, tuple[int, int, str]] = {}          # ruta → (tamaño del fichero, n, hash) del último registro anexado
_TAIL_LOCK = threading.Lock()                          # AuditChain se instancia por evento (agent/loop.py): caché y cerrojo a nivel de módulo
_KEYS: dict[str, bytes] = {}


class AuditChain:
    def __init__(self, data_dir: Path | str):
        self.dir = Path(data_dir)
        self.path = self.dir / "audit.chain.jsonl"
        self.key_path = self.dir / "audit.key"
        self._lock = threading.Lock()

    def _key(self) -> bytes:
        k = _KEYS.get(str(self.key_path))
        if k is not None and self.key_path.exists():
            return k
        if not self.key_path.exists():
            self.dir.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(secrets.token_bytes(32))
        k = _KEYS[str(self.key_path)] = self.key_path.read_bytes()
        return k

    def _last(self) -> tuple[int, str]:
        """Último (n, hash) sin leer todo el fichero: caché por ruta validada por tamaño; si no, lee solo la cola."""
        if not self.path.exists():
            return 0, GENESIS
        size = self.path.stat().st_size
        c = _TAILS.get(str(self.path))
        if c and c[0] == size:
            return c[1], c[2]
        last = b""
        with self.path.open("rb") as f:
            pos, buf = size, b""
            while pos > 0:
                step = min(65536, pos)
                pos -= step
                f.seek(pos)
                buf = f.read(step) + buf
                lines = [x for x in buf.split(b"\n") if x.strip()]
                if len(lines) >= 2 or pos == 0:
                    last = lines[-1] if lines else b""
                    break
        if not last:
            return 0, GENESIS
        try:
            d = json.loads(last.decode("utf-8"))
            return d["n"], d["hash"]
        except (ValueError, KeyError, TypeError):
            return self._last_valido()                  # última línea truncada (corte de luz a mitad de escritura)

    def _last_valido(self) -> tuple[int, str]:
        """Recorre el fichero y devuelve el último registro legible. `verify()` seguirá marcando la línea rota."""
        n, h = 0, GENESIS
        for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                d = json.loads(line)
                n, h = d["n"], d["hash"]
            except (ValueError, KeyError, TypeError):
                continue
        return n, h

    @staticmethod
    def _digest(n: int, ts: float, event: dict, prev: str) -> str:
        return hashlib.sha256(json.dumps([n, ts, event, prev], sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def append(self, event: dict) -> dict:
        with _TAIL_LOCK, self._lock:
            n, prev = self._last()
            n += 1
            ts = round(time.time(), 3)
            h = self._digest(n, ts, event, prev)
            mac = hmac.new(self._key(), h.encode(), hashlib.sha256).hexdigest()
            rec = {"n": n, "ts": ts, "event": event, "prev": prev, "hash": h, "hmac": mac}
            self.dir.mkdir(parents=True, exist_ok=True)
            falta_nl = False
            try:
                if self.path.exists() and self.path.stat().st_size:
                    with self.path.open("rb") as rf:
                        rf.seek(-1, os.SEEK_END)
                        falta_nl = rf.read(1) != b"\n"
            except OSError:
                pass
            with self.path.open("a", encoding="utf-8") as f:
                f.write(("\n" if falta_nl else "") + json.dumps(rec, ensure_ascii=False) + "\n")
            try:
                _TAILS[str(self.path)] = (self.path.stat().st_size, n, h)
            except OSError:
                _TAILS.pop(str(self.path), None)
            return rec

    def verify(self) -> dict:
        """{ok, records, broken_at, reason}"""
        if not self.path.exists():
            return {"ok": True, "records": 0}
        key, prev, n_expected = self._key(), GENESIS, 0
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            n_expected += 1
            try:
                r = json.loads(line)
            except ValueError:
                return {"ok": False, "records": n_expected - 1, "broken_at": n_expected, "reason": "registro ilegible"}
            if r.get("n") != n_expected:
                return {"ok": False, "records": n_expected - 1, "broken_at": n_expected, "reason": "falta o sobra un registro"}
            if r.get("prev") != prev:
                return {"ok": False, "records": n_expected - 1, "broken_at": n_expected, "reason": "la cadena no enlaza con el anterior"}
            if r.get("hash") != self._digest(r["n"], r["ts"], r["event"], r["prev"]):
                return {"ok": False, "records": n_expected - 1, "broken_at": n_expected, "reason": "contenido modificado"}
            if not hmac.compare_digest(r.get("hmac", ""), hmac.new(key, r["hash"].encode(), hashlib.sha256).hexdigest()):
                return {"ok": False, "records": n_expected - 1, "broken_at": n_expected, "reason": "firma HMAC no válida"}
            prev = r["hash"]
        return {"ok": True, "records": n_expected}
