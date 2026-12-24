"""core/credentials.py — broker de credenciales y cuentas (P71).

Separa tres cosas que antes iban juntas:
  · identidad/cuenta: `Account` (proveedor, etiqueta, clave en el almacén, caducidad, revocada, `generation`);
  · consentimiento de cuenta: haber conectado la cuenta NO autoriza escribir;
  · autorización de operación: `bind()` ata una aprobación a (cuenta+generación, destino, digest del contenido final).
El modelo solo ve la referencia opaca `cred:<account_id>`. El valor se resuelve DENTRO del conector con `resolve()`, que:
  1) exige una decisión «allow» del pipeline de permisos — si es deny/ask NO se consulta el almacén;
  2) comprueba revocación, caducidad y que la vinculación coincide (cambiar de cuenta o revocar sube `generation` e
     invalida aprobaciones previas; cambiar el contenido o el destino también);
  3) registra el valor como «vivo» para que `scrub()` y los eventos lo rediacten en cualquier superficie.
Los errores (`CredentialError`) nunca llevan el valor. Valores: el almacén seguro existente (mcp/secrets_store); este
módulo solo guarda METADATOS (accounts.json, 0600), sin secretos.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

_LIVE: set[str] = set()                 # valores resueltos en este proceso (solo para redactarlos)
_LOCK = threading.Lock()


class CredentialError(RuntimeError):
    """Mensaje estable y sin valores. `code`: denied | revoked | expired | binding | missing | refresh_failed | provider."""

    def __init__(self, code: str, detail: str = ""):
        self.code = code
        super().__init__(f"credencial no disponible ({code}){': ' + scrub(detail)[:120] if detail else ''}")


@dataclass
class Account:
    id: str
    provider: str
    label: str
    key: str                          # nombre en el almacén seguro (no el valor)
    expires_at: float | None = None
    revoked: bool = False
    generation: int = 1

    @property
    def ref(self) -> str:
        return f"cred:{self.id}"


def remember_live(value: str) -> None:
    if value and len(value) >= 6:
        import base64
        import json as _json
        from urllib.parse import quote
        raw = value.encode("utf-8", "ignore")
        # variantes codificadas habituales (auditoría 3-dic #12): base64 (estándar y URL), URL-encode y escapado JSON
        variantes = {value, quote(value, safe=""), _json.dumps(value)[1:-1],
                     base64.b64encode(raw).decode(), base64.urlsafe_b64encode(raw).decode(),
                     base64.b64encode(raw).decode().rstrip("="), base64.urlsafe_b64encode(raw).decode().rstrip("=")}
        with _LOCK:
            _LIVE.update(v for v in variantes if len(v) >= 6)


def scrub(text: str) -> str:
    """Sustituye cualquier valor de credencial ya resuelto por [REDACTADO]."""
    if not text or not _LIVE:
        return text
    with _LOCK:
        vivos = sorted(_LIVE, key=len, reverse=True)
    for v in vivos:
        text = text.replace(v, "[REDACTADO]")
    return text


def _scrub_any(v, depth: int = 0):
    """Tapa valores resueltos en str y, recursivamente, en listas/dicts (partes multimodales `{"type":"text","text":…}`,
    `tool_calls`…). Auditoría 3-dic #12: no falla con contenido no-str."""
    if isinstance(v, str):
        return scrub(v)
    if depth > 8:
        return v
    if isinstance(v, list):
        return [_scrub_any(x, depth + 1) for x in v]
    if isinstance(v, dict):
        return {k: (_scrub_any(x, depth + 1) if isinstance(x, (str, list, dict)) else x) for k, x in v.items()}
    return v


def scrub_messages(messages: list[dict]) -> list[dict]:
    """AND-06: copia de los mensajes del prompt con los valores de credenciales ya resueltos tapados (red de seguridad en el
    punto de ensamblado; el modelo debe ver solo `cred:<id>`). No muta la entrada. Recorre contenido no-str (listas de partes)."""
    out = []
    for m in messages:
        try:
            out.append({**m, **{k: _scrub_any(m[k]) for k in ("content", "tool_calls") if k in m}})
        except Exception:                                  # noqa: BLE001 — un mensaje raro no debe romper el ensamblado
            out.append(dict(m))
    return out


class Broker:
    def __init__(self, path: str | Path, *, getter=None, clock=time.time):
        self.path, self.clock = Path(path), clock
        self._get = getter or self._store_get
        self._lock = threading.RLock()
        self._acc: dict[str, Account] = {}
        if self.path.exists():
            for d in json.loads(self.path.read_text(encoding="utf-8") or "[]"):
                a = Account(**d)
                self._acc[a.id] = a

    @staticmethod
    def _store_get(key: str) -> str | None:
        from app.security import secrets_store
        return secrets_store.get(key)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(self.path, json.dumps([asdict(a) for a in self._acc.values()], ensure_ascii=False, indent=1))

    # ── cuentas ──────────────────────────────────────────────────────────────────────────────
    def connect(self, provider: str, label: str, key: str, *, expires_at: float | None = None) -> Account:
        """Consentimiento de cuenta: crea la referencia. No concede ninguna operación."""
        from app.security.secrets_store import validate_key_name
        with self._lock:
            a = Account(secrets.token_hex(6), provider[:40], label[:80], validate_key_name(key), expires_at)
            self._acc[a.id] = a
            self._save()
            return a

    def get(self, ref: str) -> Account:
        a = self._acc.get(ref.removeprefix("cred:"))
        if a is None:
            raise CredentialError("missing")
        return a

    def revoke(self, ref: str) -> None:
        with self._lock:
            a = self.get(ref)
            a.revoked, a.generation = True, a.generation + 1
            self._save()

    def switch(self, ref: str, *, key: str, label: str | None = None) -> Account:
        """Cambio de cuenta bajo la misma referencia: invalida toda aprobación previa."""
        from app.security.secrets_store import validate_key_name
        with self._lock:
            a = self.get(ref)
            a.key, a.label, a.generation, a.revoked = validate_key_name(key), (label or a.label)[:80], a.generation + 1, False
            self._save()
            return a

    def renew(self, ref: str, refresher, *, expires_at: float | None) -> None:
        """`refresher(account)` obtiene y GUARDA el token nuevo en el almacén; si falla, error sin valores."""
        with self._lock:
            a = self.get(ref)
            try:
                refresher(a)
            except Exception as exc:                 # noqa: BLE001
                raise CredentialError("refresh_failed", type(exc).__name__) from None
            a.expires_at = expires_at
            self._save()

    def describe(self, ref: str) -> dict:
        """Lo que se enseña antes de una escritura: destino y cuenta, nunca el valor."""
        a = self.get(ref)
        return {"ref": a.ref, "provider": a.provider, "label": a.label, "revoked": a.revoked,
                "expired": bool(a.expires_at and a.expires_at <= self.clock())}

    # ── autorización de operación ───────────────────────────────────────────────────────────
    def bind(self, ref: str, destination: str, content: str | bytes) -> str:
        a = self.get(ref)
        c = content.encode() if isinstance(content, str) else content
        return hashlib.sha256(f"{a.id}|{a.generation}|{destination}|".encode() + hashlib.sha256(c).digest()).hexdigest()

    def resolve(self, ref: str, *, decision, binding: str | None = None, destination: str = "",
                content: str | bytes = b"") -> str:
        kind = getattr(decision, "kind", decision)
        if kind != "allow":
            raise CredentialError("denied")         # ANTES de tocar el almacén
        a = self.get(ref)
        if a.revoked:
            raise CredentialError("revoked")
        if a.expires_at and a.expires_at <= self.clock():
            raise CredentialError("expired")
        if binding is not None and binding != self.bind(ref, destination, content):
            raise CredentialError("binding")
        try:
            v = self._get(a.key)
        except Exception as exc:                     # noqa: BLE001
            raise CredentialError("provider", type(exc).__name__) from None
        if not v:
            raise CredentialError("missing")
        remember_live(v)
        return v
