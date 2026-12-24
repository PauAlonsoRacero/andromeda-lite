"""providers/pseudonym.py — desensibilización REVERSIBLE para proveedores remotos (NEW-30).

Las entidades S2 (nombres con indicio, correos, direcciones, teléfonos, rutas con el usuario) se cambian por marcadores
estables `[[EMAIL_1]]`, `[[NAME_2]]`… antes de enviar; la respuesta se restaura en local. El mapa valor↔marcador:
  · NUNCA se envía ni se registra (el registro de decisiones solo guarda tipos y recuentos);
  · tiene el ámbito de la conversación (`conversation_scope(id)`); sin ámbito vive solo en memoria durante la llamada
    (incógnito y llamadas sueltas no guardan nada);
  · con ámbito se guarda cifrado (AES-256-GCM, `cryptography`, la misma que usan las copias cifradas) en
    `<datos>/privacy/pseudonyms/<sha256(id)>.bin`. La clave vive en el almacén de secretos (llavero) si está iniciado; si
    no, es efímera del proceso (al reiniciar no se puede descifrar: los marcadores de turnos viejos se quedan como texto).
Un texto que ya contenga algo con forma de marcador se protege como literal (`[[LIT_n]]`): la ida y vuelta no pierde nada.
Al volver, un marcador DESCONOCIDO en el argumento de una herramienta invalida esa llamada (no se adivina el destino).
"""
from __future__ import annotations

import base64
import contextlib
import contextvars
import hashlib
import json
import logging
import os
import re
import threading
from collections import OrderedDict
from pathlib import Path

from . import sensitivity as sens

logger = logging.getLogger("andromeda.privacy")

TAGS = {"correo": "EMAIL", "direccion": "ADDRESS", "telefono": "PHONE", "nombre": "NAME", "ruta_usuario": "PATH"}
MARKER_RX = re.compile(r"\[\[\s*([A-Za-z]+)[ _]?(\d+)\s*\]\]")
_KEY_NAME = "PSEUDONYM_MAP_KEY"
_scope: contextvars.ContextVar[str | None] = contextvars.ContextVar("andromeda_pseudonym_scope", default=None)
_CACHE: OrderedDict[str, PseudonymMap] = OrderedDict()
_CACHE_MAX = 64
_LOCK = threading.Lock()
_EPHEMERAL_KEY: bytes | None = None


def _norm(tag: str, n: str) -> str:
    return f"[[{tag.upper()}_{int(n)}]]"


class PseudonymMap:
    def __init__(self, scope: str | None = None):
        self.scope = scope
        self.fwd: dict[str, str] = {}          # valor → marcador
        self.back: dict[str, str] = {}         # marcador → valor
        self.count: dict[str, int] = {}
        self.dirty = False
        self._lock = threading.Lock()

    # ── ida ──────────────────────────────────────────────────────────────────────────────────────────────────────
    def _marker(self, value: str, tag: str) -> str:
        with self._lock:
            mk = self.fwd.get(value)
            if mk is None:
                self.count[tag] = self.count.get(tag, 0) + 1
                mk = f"[[{tag}_{self.count[tag]}]]"
                self.fwd[value], self.back[mk] = mk, value
                self.dirty = True
            return mk

    def marker_for(self, value: str) -> str | None:
        return self.fwd.get(value)

    def pseudonymize(self, text: str) -> str:
        text = text or ""
        tramos = [(m.start(), m.end(), "LIT") for m in MARKER_RX.finditer(text)]
        for a, b, kind in sens.spans_to_hide(sens.classify(text)):
            if not any(x < b and a < y for x, y, _ in tramos):
                tramos.append((a, b, TAGS.get(kind, "DATA")))
        out, pos = [], 0
        for a, b, tag in sorted(tramos):
            out += [text[pos:a], self._marker(text[a:b], tag)]
            pos = b
        return "".join(out) + text[pos:]

    # ── vuelta ───────────────────────────────────────────────────────────────────────────────────────────────────
    def unknown(self, text: str) -> list[str]:
        return [_norm(*m.groups()) for m in MARKER_RX.finditer(text or "") if _norm(*m.groups()) not in self.back]

    def restore(self, text: str) -> str:
        """Una sola pasada: un valor restaurado nunca se vuelve a interpretar. Lo desconocido se queda como está."""
        return MARKER_RX.sub(lambda m: self.back.get(_norm(*m.groups()), m.group(0)), text or "")

    def restore_args(self, args) -> tuple[object, list[str]]:
        """(argumentos con los valores reales, marcadores desconocidos)."""
        malos: list[str] = []

        def r(x):
            if isinstance(x, str):
                malos.extend(self.unknown(x))
                return self.restore(x)
            if isinstance(x, dict):
                return {k: r(v) for k, v in x.items()}
            if isinstance(x, list):
                return [r(v) for v in x]
            return x
        return r(args), malos

    # ── almacenamiento local cifrado ─────────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _path(scope: str) -> Path:
        from app.platform_support.paths import data_dir
        return data_dir() / "privacy" / "pseudonyms" / (hashlib.sha256(scope.encode("utf-8")).hexdigest()[:40] + ".bin")

    def save(self) -> bool:
        if not self.scope or not self.dirty:
            return False
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError:                      # sin cifrado no se guarda en disco (sigue en memoria)
            return False
        from app.platform_support.fsutil import atomic_write_bytes
        with self._lock:
            plano = json.dumps({"fwd": self.fwd, "count": self.count}, ensure_ascii=False).encode("utf-8")
        nonce = os.urandom(12)
        aad = self._path(self.scope).name.encode()
        atomic_write_bytes(self._path(self.scope), b"APM1" + nonce + AESGCM(_key()).encrypt(nonce, plano, aad))
        self.dirty = False
        return True

    @classmethod
    def load(cls, scope: str) -> PseudonymMap:
        m = cls(scope)
        p = cls._path(scope)
        try:
            raw = p.read_bytes()
        except OSError:
            return m
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            if raw[:4] != b"APM1":
                raise ValueError("formato")
            d = json.loads(AESGCM(_key()).decrypt(raw[4:16], raw[16:], p.name.encode()).decode("utf-8"))
            m.fwd = {str(k): str(v) for k, v in d.get("fwd", {}).items()}
            m.back = {v: k for k, v in m.fwd.items()}
            m.count = {str(k): int(v) for k, v in d.get("count", {}).items()}
        except Exception as exc:                 # noqa: BLE001 — clave efímera de otra sesión o archivo dañado: mapa nuevo
            logger.info("mapa de seudónimos no recuperable (%s): se empieza uno nuevo", type(exc).__name__)
        return m


def _key() -> bytes:
    """Clave AES-256 del mapa: en el almacén de secretos (llavero) si está iniciado; si no, efímera del proceso."""
    global _EPHEMERAL_KEY
    try:
        from app.security import secrets_store
        if secrets_store._path is not None:                                   # noqa: SLF001 — almacén iniciado
            k = secrets_store.get(_KEY_NAME)
            if not k:
                k = base64.b64encode(os.urandom(32)).decode()
                secrets_store.set_key(_KEY_NAME, k)
            return base64.b64decode(k)
    except Exception as exc:                     # noqa: BLE001
        logger.info("clave del mapa de seudónimos en memoria (%s)", type(exc).__name__)
    if _EPHEMERAL_KEY is None:
        _EPHEMERAL_KEY = os.urandom(32)
    return _EPHEMERAL_KEY


@contextlib.contextmanager
def conversation_scope(scope: str | None):
    """Ámbito de conversación para el mapa (None o incógnito = solo memoria de la llamada)."""
    tok = _scope.set(str(scope) if scope else None)
    try:
        yield
    finally:
        _scope.reset(tok)


def current_map() -> PseudonymMap:
    s = _scope.get()
    if not s:
        return PseudonymMap()
    with _LOCK:
        m = _CACHE.get(s)
        if m is None:
            m = PseudonymMap.load(s)
            _CACHE[s] = m
            while len(_CACHE) > _CACHE_MAX:
                _CACHE.popitem(last=False)
        _CACHE.move_to_end(s)
        return m


def forget(scope: str) -> None:
    """Borra el mapa de una conversación (memoria y disco): al eliminar la conversación."""
    with _LOCK:
        _CACHE.pop(scope, None)
    with contextlib.suppress(OSError):
        PseudonymMap._path(scope).unlink()


class StreamRestorer:
    """Restaura marcadores en un stream aunque lleguen partidos entre trozos."""

    def __init__(self, m: PseudonymMap, hold: int = 48):
        self.m, self.hold, self.buf = m, hold, ""

    def feed(self, chunk: str) -> str:
        self.buf += chunk or ""
        i = self.buf.rfind("[")
        corte = len(self.buf)
        if i >= 0 and "]]" not in self.buf[i:] and len(self.buf) - i <= self.hold:
            j = self.buf.rfind("[[", 0, i + 1)
            corte = j if j >= 0 and len(self.buf) - j <= self.hold else i
        out, self.buf = self.buf[:corte], self.buf[corte:]
        return self.m.restore(out)

    def flush(self) -> str:
        out, self.buf = self.buf, ""
        return self.m.restore(out)
