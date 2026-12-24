"""core/delivery.py — validación y entrega durable de resultados (P74).

Dos estados INDEPENDIENTES por resultado:
  producción  producing | produced | invalid | failed_generation
  entrega     pending | delivered | failed_delivery | ambiguous | revoked
Reglas:
  · `produce()` genera en un temporal, valida (`docgen.validate.validate_output` + límites/tipo/preview), y SOLO si pasa lo
    publica (escritura atómica con versión previa) y guarda metadatos ANTES de anunciar: nunca se anuncia un archivo listo
    sin poder acceder a él; un temporal nunca se publica como final.
  · Validación fallida ≠ generación fallida: el archivo se conserva como `invalid` (en `pendientes/`) para inspección.
  · `deliver()` reintenta según la semántica del destino: `idempotent=True` (copiar a carpeta, escribir en disco) reintenta;
    un destino externo no idempotente que responde de forma ambigua queda `ambiguous` y NO se reenvía solo.
  · Disco lleno (ENOSPC) → failed_generation con motivo claro; archivo corrupto → invalid; preview insegura → se bloquea
    la preview (no el archivo).
  · `revoke()` deja `revoked`: `fetch()` lo rechaza aunque el archivo exista.
  · Los fallos van al timeline (`emit`) y al estado final; `recover()` devuelve lo ya producido tras una desconexión.
Registro durable: `deliveries.json` en la carpeta de datos (atómico), con `retention_days` explícita por referencia.
"""
from __future__ import annotations

import errno
import json
import os
import secrets
import shutil
import tempfile
import time
from pathlib import Path

MAX_BYTES = 200 << 20
TIPOS = {".docx", ".xlsx", ".pptx", ".pdf", ".md", ".txt", ".csv", ".json", ".html", ".png", ".jpg", ".jpeg", ".svg"}
PREVIEW_SEGURA = {".md", ".txt", ".csv", ".json", ".png", ".jpg", ".jpeg", ".pdf", ".docx", ".xlsx", ".pptx"}
_MAGIC = {".png": b"\x89PNG", ".pdf": b"%PDF", ".jpg": b"\xff\xd8", ".jpeg": b"\xff\xd8", ".docx": b"PK", ".xlsx": b"PK", ".pptx": b"PK"}


class DeliveryError(RuntimeError):
    pass


def _check(path: Path, *, max_bytes: int = MAX_BYTES) -> tuple[list[str], bool]:
    """(problemas, preview_permitida)."""
    ext = path.suffix.lower()
    probs = []
    if ext not in TIPOS:
        probs.append(f"tipo no admitido: {ext or '(sin extensión)'}")
    if not path.is_file():
        return ["el archivo no existe"], False
    n = path.stat().st_size
    if n == 0:
        probs.append("archivo vacío")
    if n > max_bytes:
        probs.append(f"supera el límite ({n} > {max_bytes} bytes)")
    cab = path.read_bytes()[:8] if n else b""
    if ext in _MAGIC and not cab.startswith(_MAGIC[ext]):
        probs.append("cabecera no coincide con el tipo (archivo corrupto o renombrado)")
    if ext in (".docx", ".xlsx", ".pptx", ".pdf") and not probs:
        from app.docspec.pipeline.validate import validate_output
        probs += validate_output(path)
    preview = ext in PREVIEW_SEGURA and not probs
    if ext in (".html", ".svg"):
        preview = False                                     # scripts posibles: nunca preview directa (solo descarga)
    return probs, preview


class DeliveryStore:
    def __init__(self, data_dir: str | Path, *, clock=time.time, emit=None):
        self.dir = Path(data_dir) / "entregas"
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "pendientes").mkdir(exist_ok=True)
        self.path = self.dir / "deliveries.json"
        self.clock, self.emit = clock, emit or (lambda *a, **k: None)
        self._db: dict[str, dict] = {}
        try:
            self._db = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass

    def _save(self) -> None:
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(self.path, json.dumps(self._db, ensure_ascii=False))

    def _ev(self, ref: str, tipo: str, **kw) -> None:
        self.emit(tipo, {"artifact_id": ref, **kw})

    # ── producción ──────────────────────────────────────────────────────────────────────────
    def produce(self, name: str, builder, *, run_id: str | None = None, retention_days: int = 30, max_bytes: int = MAX_BYTES) -> dict:
        """`builder(tmp_path)` escribe el archivo en un temporal. Devuelve el registro (estado final de producción)."""
        ref = secrets.token_hex(8)
        rec = {"ref": ref, "name": Path(name).name, "run_id": run_id, "production": "producing", "delivery": "pending",
               "path": None, "size": 0, "preview": False, "problems": [], "error": None, "created": self.clock(),
               "expires": self.clock() + retention_days * 86400, "attempts": 0}
        self._db[ref] = rec
        self._save()
        tmpdir = Path(tempfile.mkdtemp(prefix="andromeda-prod-", dir=self.dir))
        tmp = tmpdir / rec["name"]
        try:
            builder(tmp)
        except OSError as exc:
            rec["production"] = "failed_generation"
            rec["error"] = "disco lleno" if exc.errno == errno.ENOSPC else f"OSError: {exc.strerror or exc}"
        except Exception as exc:                            # noqa: BLE001
            rec["production"], rec["error"] = "failed_generation", f"{type(exc).__name__}: {str(exc)[:160]}"
        if rec["production"] == "producing":
            probs, prev = _check(tmp, max_bytes=max_bytes)
            rec["problems"], rec["preview"] = probs, prev
            if probs:
                dest = self.dir / "pendientes" / f"{ref}-{rec['name']}"
                try:
                    shutil.move(str(tmp), dest)
                    rec["path"] = str(dest)
                except OSError:
                    pass
                rec["production"] = "invalid"
            else:
                final = self.dir / f"{ref}-{rec['name']}"
                os.replace(tmp, final)                      # atómico; el temporal nunca es «final»
                rec["path"], rec["size"], rec["production"] = str(final), final.stat().st_size, "produced"
        shutil.rmtree(tmpdir, ignore_errors=True)
        self._save()                                        # metadatos guardados ANTES de anunciar
        if rec["production"] == "produced":
            self._ev(ref, "artifact.ready", kind=Path(rec["name"]).suffix.lstrip(".") or "file", title=rec["name"])
        else:
            self._ev(ref, "tool.finished", call_id=ref, tool="produce", ok=False, error_code="tool_error",
                     result_preview=rec["error"] or "; ".join(rec["problems"])[:200])
        return dict(rec)

    # ── entrega ─────────────────────────────────────────────────────────────────────────────
    def deliver(self, ref: str, sender, *, idempotent: bool, max_attempts: int = 3) -> dict:
        """`sender(path) -> True|False|None` (None = respuesta ambigua). Reintenta solo si el destino es idempotente."""
        rec = self._db.get(ref)
        if rec is None or rec["production"] != "produced":
            raise DeliveryError("no hay resultado producido y válido que entregar")
        if rec["delivery"] == "revoked":
            raise DeliveryError("permiso revocado")
        intentos = max_attempts if idempotent else 1
        for _ in range(intentos):
            if rec["delivery"] == "ambiguous" and not idempotent:
                break                                       # nunca se reenvía un envío ambiguo
            rec["attempts"] += 1
            try:
                r = sender(rec["path"])
            except Exception as exc:                        # noqa: BLE001
                rec["delivery"], rec["error"] = "failed_delivery", f"{type(exc).__name__}: {str(exc)[:160]}"
                continue
            if r is True:
                rec["delivery"], rec["error"] = "delivered", None
                break
            rec["delivery"] = "ambiguous" if r is None else "failed_delivery"
            if r is None:
                rec["error"] = "el destino no confirmó ni rechazó la entrega"
                break
        self._save()
        if rec["delivery"] != "delivered":
            self._ev(ref, "tool.finished", call_id=ref, tool="deliver", ok=False, error_code="tool_error",
                     result_preview=rec["error"] or rec["delivery"])
        return dict(rec)

    def revoke(self, ref: str) -> None:
        if ref in self._db:
            self._db[ref]["delivery"] = "revoked"
            self._save()

    def fetch(self, ref: str) -> Path:
        """Recuperar un resultado ya producido (p. ej. tras una desconexión). Comprueba permiso y existencia real."""
        rec = self._db.get(ref)
        if rec is None or rec["production"] != "produced":
            raise DeliveryError("no existe o no se produjo correctamente")
        if rec["delivery"] == "revoked":
            raise DeliveryError("permiso revocado")
        if rec["expires"] < self.clock():
            raise DeliveryError("caducado por retención")
        p = Path(rec["path"] or "")
        if not p.is_file():
            raise DeliveryError("el archivo ya no está en disco")
        return p

    def recover(self, run_id: str | None = None) -> list[dict]:
        return [dict(r) for r in self._db.values() if r["production"] == "produced" and (run_id is None or r["run_id"] == run_id)]

    def get(self, ref: str) -> dict | None:
        r = self._db.get(ref)
        return dict(r) if r else None

    def purge(self) -> int:
        ahora, n = self.clock(), 0
        for ref, r in list(self._db.items()):
            if r["expires"] < ahora:
                try:
                    if r.get("path"):
                        Path(r["path"]).unlink(missing_ok=True)
                except OSError:
                    pass
                self._db.pop(ref)
                n += 1
        if n:
            self._save()
        return n
