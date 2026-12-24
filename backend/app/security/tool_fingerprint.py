"""fingerprint.py — huella TOFU de las herramientas MCP (Fase 1.5).

Un servidor MCP puede cambiar el nombre, la descripción o el esquema de una herramienta DESPUÉS de que el usuario la aprobara
(«rug pull»: la descripción es texto que el modelo obedece). Aquí se guarda, por servidor, el SHA-256 de (nombre + descripción +
esquema) de cada herramienta:

  · primera vez que se ve un servidor → TOFU: se registran sus herramientas como vistas por el usuario al activarlo;
  · después, una herramienta NUEVA o CAMBIADA queda BLOQUEADA (no se ofrece al modelo) hasta que el usuario la reapruebe,
    viendo la diferencia;
  · una herramienta que desaparece se anota, no bloquea.

Todo es local: no se envía ninguna descripción a ningún escáner en la nube. Solo ayuda a detectar CAMBIOS: no demuestra que la
herramienta, la primera vez, fuese inocente.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import threading
from pathlib import Path

class FingerprintError(Exception):
    """El almacén de huellas no se puede leer o escribir con fiabilidad: no se verifica nada (falla cerrado, sin TOFU nuevo)."""


MAX_TEXT = 8000          # tope de la VISTA (descripción y esquema) que se guarda y se enseña: nunca es lo que se compara
MAX_CANON = 512 * 1024   # V2-MCP-01: tope del canónico ÍNTEGRO que se hashea; por encima la herramienta no es verificable


def _canon(schema) -> str:
    return json.dumps(schema if schema is not None else {}, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def fingerprint(name: str, description: str, schema) -> str:
    h = hashlib.sha256()
    for part in (name or "", description or "", _canon(schema)):
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def diff_text(old: dict | None, new: dict) -> str:
    """Diferencia legible entre la definición aprobada y la actual (descripción y esquema). Es una VISTA: si el esquema se guardó
    truncado no es JSON válido y se muestra como texto; nada de esto decide la confianza (la decide la huella `fp`)."""
    def lines(d: dict | None) -> list[str]:
        if not d:
            return []
        raw = d.get("schema") or "{}"
        try:
            sch = json.dumps(json.loads(raw), sort_keys=True, ensure_ascii=False, indent=1).splitlines()
        except (ValueError, TypeError, RecursionError):
            sch = [str(raw), "[… vista truncada: la huella se calcula sobre el esquema completo]"]
        return ["# descripción", *(d.get("description") or "").splitlines(), "# esquema", *sch]
    out = difflib.unified_diff(lines(old), lines(new), "aprobada", "actual", lineterm="", n=1)
    return "\n".join(list(out)[:120])


class FingerprintStore:
    def __init__(self, data_dir: Path | str):
        self.path = Path(data_dir) / "mcp_fingerprints.json"
        self._lock = threading.Lock()

    def _load(self, strict: bool = False) -> dict:
        """`strict` (la usa `check`): un archivo que existe pero está corrupto/ilegible NO equivale a «primera vez» (sería un TOFU
        nuevo sobre algo que pudo ser manipulado): lanza FingerprintError. Sin archivo = primera vez, como siempre."""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as exc:
            if strict:
                raise FingerprintError("no se pudo leer el almacén de huellas") from exc
            return {}
        try:
            d = json.loads(raw)
        except ValueError as exc:
            if strict:
                raise FingerprintError("el almacén de huellas está dañado") from exc
            return {}
        if not isinstance(d, dict):
            if strict:
                raise FingerprintError("el almacén de huellas tiene un formato inválido")
            return {}
        return d

    def _save(self, d: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(self.path, json.dumps(d, ensure_ascii=False, indent=1))

    @staticmethod
    def _entry(t) -> dict:
        """Huella sobre el canónico ÍNTEGRO (hasta MAX_CANON); `description`/`schema` son solo la vista truncada. Una definición por
        encima del tope no se puede verificar: queda `oversize` (sin huella aprobable)."""
        schema = _canon(getattr(t, "input_schema", None))
        desc = (getattr(t, "description", "") or "")
        view = {"description": desc[:MAX_TEXT], "schema": schema[:MAX_TEXT],
                "truncated": len(desc) > MAX_TEXT or len(schema) > MAX_TEXT}
        if len(desc) > MAX_CANON or len(schema) > MAX_CANON:
            return {"fp": "", "oversize": True, **view}
        return {"fp": fingerprint(t.name, desc, getattr(t, "input_schema", None)), **view}

    @staticmethod
    def entry_fp(t) -> str:
        """Huella actual de una herramienta viva (vacía si es inverificable por tamaño)."""
        return FingerprintStore._entry(t)["fp"]

    def check(self, scope: str, tools: list) -> dict:
        """Compara las herramientas actuales con las aprobadas. Devuelve {blocked: {nombre: info}, removed: [...], first_use: bool}."""
        from app.platform_support.fsutil import locked
        with self._lock, locked(self.path):
            data = self._load(strict=True)
            sc = data.setdefault(scope, {"approved": {}, "pending": {}})
            if not isinstance(sc, dict) or not isinstance(sc.get("approved"), dict) or not isinstance(sc.get("pending"), dict):
                raise FingerprintError("el almacén de huellas tiene un formato inválido")
            cur = {t.name: self._entry(t) for t in tools}
            first = not sc["approved"] and not sc["pending"]
            if first:                                                        # TOFU (solo lo verificable)
                sc["approved"] = {n: e for n, e in cur.items() if not e.get("oversize")}
                sobran = {n: e for n, e in cur.items() if e.get("oversize")}
                sc["pending"] = {n: {"kind": "oversize", "fp": "", "description": e["description"], "schema": e["schema"]} for n, e in sobran.items()}
                self._save(data)
                return {"blocked": {n: {"kind": "oversize", "diff": "definición demasiado grande para verificarla: no se ofrece"} for n in sobran},
                        "removed": [], "first_use": True}
            blocked, pending = {}, {}
            for name, e in cur.items():
                old = sc["approved"].get(name)
                if e.get("oversize"):
                    pending[name] = {"kind": "oversize", "fp": "", "description": e["description"], "schema": e["schema"]}
                    blocked[name] = {"kind": "oversize", "diff": "definición demasiado grande para verificarla: no se ofrece"}
                    continue
                if old is not None and old.get("fp") == e["fp"]:
                    continue
                kind = "new" if old is None else "changed"
                info = {"kind": kind, "fp": e["fp"], "description": e["description"], "schema": e["schema"]}
                pending[name] = info
                blocked[name] = {"kind": kind, "diff": diff_text(old, e)}
            removed = sorted(set(sc["approved"]) - set(cur))
            sc["pending"] = pending
            self._save(data)
            return {"blocked": blocked, "removed": removed, "first_use": False}

    def pending(self, scope: str) -> dict:
        sc = self._load().get(scope) or {}
        if not isinstance(sc, dict):
            return {}
        old = sc.get("approved") or {}
        pend = sc.get("pending") or {}
        if not isinstance(old, dict) or not isinstance(pend, dict):
            return {}
        return {n: {"kind": p.get("kind", "changed"), "diff": diff_text(old.get(n), p), "fp": p.get("fp", "")}
                for n, p in pend.items() if isinstance(p, dict)}

    def approve(self, scope: str, tool: str, expected_fp: str | None = None, current_fp: str | None = None) -> bool:
        """El usuario reaprueba UNA herramienta tras ver la diferencia (compare-and-set sobre la huella).

        V2-MCP-01: si se indica `expected_fp` (la huella que se MOSTRÓ al usuario) debe ser igual a la pendiente; si se indica
        `current_fp` (la de la herramienta viva ahora) también. Así un cambio entre vista previa y aprobación no abre confianza.
        Un almacén dañado, una definición inverificable (`oversize`) o un fallo al escribir → False, sin tocar nada."""
        from app.platform_support.fsutil import locked
        with self._lock, locked(self.path):
            try:
                data = self._load(strict=True)
            except FingerprintError:
                return False
            sc = data.get(scope)
            if not isinstance(sc, dict) or not isinstance(sc.get("pending"), dict):
                return False
            p = sc["pending"].get(tool)
            if not isinstance(p, dict) or not p.get("fp") or p.get("kind") == "oversize":
                return False
            if expected_fp is not None and expected_fp != p["fp"]:
                return False
            if current_fp is not None and current_fp != p["fp"]:
                return False
            if not isinstance(sc.get("approved"), dict):
                return False
            sc["pending"].pop(tool)
            sc["approved"][tool] = {k: p[k] for k in ("fp", "description", "schema")}
            try:
                self._save(data)
            except OSError:
                return False
            return True

    def forget(self, scope: str) -> None:
        with self._lock:
            data = self._load()
            if data.pop(scope, None) is not None:
                self._save(data)
