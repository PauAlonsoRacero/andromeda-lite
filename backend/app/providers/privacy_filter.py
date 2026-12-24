"""providers/privacy_filter.py — filtro de privacidad LOCAL antes de la nube (AND-256).

Complementa a `sensitivity.py` + `gate.py` (NEW-29/30), que ya clasifican S1/S2/S3 y seudonimizan S2 de forma reversible. Lo que añade:
  · identificadores que el clasificador trataba como «privado» (DNI/NIE, IBAN, tarjeta) y los secretos se REDACTAN en vez de bloquear
    toda la llamada (los que no se pueden sustituir con seguridad —clave privada o SSH— siguen bloqueando);
  · métodos configurables: `marker` ([PERSONA_1]), `fake` (valor ficticio coherente y válido: DNI con letra correcta, IBAN con dígitos
    de control), `hash` ([DNI:3fa9c1d2], con sal local) y `date_shift` (fechas desplazadas un número fijo de días + marcadores);
  · correspondencia valor↔sustituto SOLO en memoria local (nunca sale) y reescritura de la respuesta (texto, `thinking`, argumentos de
    herramientas y stream partido entre trozos);
  · `prepare()` es la ÚNICA función que construye lo que sale y `preview()` devuelve exactamente eso (misma huella SHA-256);
  · falla cerrado: cualquier excepción del detector lanza `PrivacyFilterError` (error_key `err.sensitive_local_only`) y no se envía nada.
Opt-in coherente con «Sin red»: `ANDROMEDA_PRIVACY_FILTER` = off (por defecto) | marker | fake | hash | date_shift. No abre red alguna; con
un modelo LOCAL no aplica (`applies_to`). El gate sigue clasificando DESPUÉS, así que lo que quede privado se bloquea igual.
Límites honestos: solo reglas y validadores (sin modelo de entidades: los nombres solo se detectan con indicio como «me llamo»/«Sr.»);
el recall no es del 100 %; no protege contra inferencia por contexto; un valor ficticio podría coincidir con uno real ajeno.
"""
from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass, field

from . import sensitivity as sens
from .base import ProviderError

METHODS = ("marker", "fake", "hash", "date_shift")
_TAG = {"documento_identidad": "DNI", "cuenta_bancaria": "IBAN", "tarjeta": "TARJETA", "telefono": "TELEFONO", "correo": "CORREO",
        "direccion": "DIRECCION", "nombre": "PERSONA", "ruta_usuario": "RUTA", "clave_api": "SECRETO", "jwt": "SECRETO",
        "credencial": "SECRETO", "bearer": "SECRETO"}
_BLOCK = frozenset(("clave_privada", "clave_ssh"))
_DNI_LETRAS = "TRWAGMYFPDXBNJZSQVHLCKE"
_DATE_DMY = re.compile(r"\b(\d{2})/(\d{2})/(\d{4})\b")
_DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


class PrivacyFilterError(ProviderError):
    error_key = "err.sensitive_local_only"


def enabled_method() -> str | None:
    v = os.environ.get("ANDROMEDA_PRIVACY_FILTER", "off").strip().lower()
    return v if v in METHODS else None


def applies_to(provider) -> bool:
    """Solo proveedores remotos: con un modelo local el filtro no aplica."""
    return not bool(getattr(provider, "local", False))


@dataclass
class Prepared:
    messages: list
    kinds: dict = field(default_factory=dict)
    digest: str = ""


def digest_of(messages) -> str:
    return hashlib.sha256(json.dumps(messages, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


class CloudPrivacyFilter:
    def __init__(self, method: str = "marker", *, seed: int | None = None):
        if method not in METHODS:
            raise ValueError(f"método desconocido: {method}")
        self.method = method
        self._salt = secrets.token_hex(8)
        self._shift = (secrets.randbelow(59) + 1) * (1 if secrets.randbelow(2) else -1) if seed is None else seed
        self.fwd: dict[tuple[str, str], str] = {}      # (etiqueta, valor) → sustituto
        self.back: dict[str, str] = {}                 # sustituto → valor (SOLO local)
        self._n: dict[str, int] = {}

    # ── sustitutos ────────────────────────────────────────────────────────────────────────────────────────────
    def _fake(self, tag: str, n: int) -> str | None:
        if tag == "DNI":
            num = 90000000 + n
            return f"{num}{_DNI_LETRAS[num % 23]}"
        if tag == "IBAN":
            cuenta = f"{n:020d}"
            dc = 98 - int(str(int("".join(str(int(c, 36)) for c in cuenta + "ES00"))) ) % 97
            return f"ES{dc:02d}{cuenta}"
        if tag == "TELEFONO":
            return f"600{n:06d}"
        if tag == "CORREO":
            return f"usuario{n}@ejemplo.invalid"
        if tag == "PERSONA":
            return f"Persona Ficticia{'' if n == 1 else ' ' + str(n)}"
        return None

    def _sub(self, tag: str, value: str) -> str:
        k = (tag, value)
        if k in self.fwd:
            return self.fwd[k]
        self._n[tag] = n = self._n.get(tag, 0) + 1
        rep = None
        if self.method == "fake":
            rep = self._fake(tag, n)
        elif self.method == "hash":
            rep = f"[{tag}:{hashlib.sha256((self._salt + value).encode()).hexdigest()[:8]}]"
        if rep is None:
            rep = f"[{tag}_{n}]"
        while rep in self.back and self.back[rep] != value:         # colisión improbable: se desambigua
            n += 1
            self._n[tag] = n
            rep = f"[{tag}_{n}]"
        self.fwd[k] = rep
        self.back[rep] = value
        return rep

    def _shift_date(self, m: re.Match, iso: bool) -> str:
        try:
            d = _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if iso else _dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return m.group(0)
        n = d + _dt.timedelta(days=self._shift)
        rep = n.isoformat() if iso else n.strftime("%d/%m/%Y")
        self.back.setdefault(rep, m.group(0))
        return rep

    # ── ida ───────────────────────────────────────────────────────────────────────────────────────────────────
    def redact(self, text: str) -> tuple[str, dict]:
        if not text:
            return text, {}
        try:
            fs = sens._scan(text)                                     # noqa: SLF001 — mismo detector que el gate
        except Exception as exc:                                      # noqa: BLE001 — falla cerrado
            raise PrivacyFilterError("el detector de privacidad falló: no se envía nada") from exc
        kinds: dict[str, int] = {}
        for f in fs:
            if f.kind in _BLOCK:
                raise PrivacyFilterError("contenido con clave privada: no se envía nada")
        spans: list[tuple[int, int, str]] = []
        for f in sorted((f for f in fs if f.kind in _TAG), key=lambda f: (f.start, -(f.end - f.start))):
            if f.end > f.start and not any(a < f.end and f.start < b for a, b, _ in spans):
                spans.append((f.start, f.end, _TAG[f.kind]))
        out, pos = [], 0
        for a, b, tag in sorted(spans):
            out += [text[pos:a], self._sub(tag, text[a:b])]
            pos = b
            kinds[tag] = kinds.get(tag, 0) + 1
        res = "".join(out) + text[pos:]
        if self.method == "date_shift":
            res = _DATE_DMY.sub(lambda m: self._shift_date(m, False), res)
            res = _DATE_ISO.sub(lambda m: self._shift_date(m, True), res)
        return res, kinds

    def prepare(self, messages: list[dict]) -> Prepared:
        """Copia de los mensajes tal y como SALDRÍAN. El gate envía `prepared.messages`; la vista previa muestra lo mismo."""
        msgs = copy.deepcopy(messages or [])
        kinds: dict[str, int] = {}

        def add(k):
            for a, n in k.items():
                kinds[a] = kinds.get(a, 0) + n

        def red(x):
            if isinstance(x, str):
                t, k = self.redact(x)
                add(k)
                return t
            if isinstance(x, dict):
                return {a: red(b) for a, b in x.items()}
            if isinstance(x, list):
                return [red(b) for b in x]
            return x
        for m in msgs:
            if isinstance(m.get("content"), (str, list)):
                m["content"] = red(m["content"])
            for tc in m.get("tool_calls") or []:
                fn = (tc or {}).get("function")
                if isinstance(fn, dict) and "arguments" in fn:
                    fn["arguments"] = red(fn["arguments"])
        return Prepared(messages=msgs, kinds=kinds, digest=digest_of(msgs))

    def preview(self, messages: list[dict]) -> dict:
        p = self.prepare(messages)
        return {"messages": p.messages, "kinds": p.kinds, "digest": p.digest, "method": self.method}

    # ── vuelta ────────────────────────────────────────────────────────────────────────────────────────────────
    def _rx(self):
        if not self.back:
            return None
        return re.compile("|".join(re.escape(k) for k in sorted(self.back, key=len, reverse=True)))

    def restore(self, text: str) -> str:
        rx = self._rx()
        if not text or rx is None:
            return text
        return rx.sub(lambda m: self.back[m.group(0)], text)         # una sola pasada: lo restaurado no se reinterpreta

    def restore_result(self, r):
        r.content = self.restore(r.content)
        r.thinking = self.restore(getattr(r, "thinking", "") or "")
        for tc in r.tool_calls or []:
            fn = (tc or {}).get("function")
            if isinstance(fn, dict):
                fn["arguments"] = self._restore_any(fn.get("arguments"))
        return r

    def _restore_any(self, x):
        if isinstance(x, str):
            return self.restore(x)
        if isinstance(x, dict):
            return {k: self._restore_any(v) for k, v in x.items()}
        if isinstance(x, list):
            return [self._restore_any(v) for v in x]
        return x

    def stream_restorer(self) -> StreamRestorer:
        return StreamRestorer(self)


class StreamRestorer:
    """Restaura en un stream aunque un sustituto llegue partido entre trozos."""

    def __init__(self, flt: CloudPrivacyFilter):
        self.f, self.buf = flt, ""

    def feed(self, chunk: str) -> str:
        self.buf += chunk or ""
        rx = self.f._rx()                                             # noqa: SLF001
        if rx is None:
            out, self.buf = self.buf, ""
            return out
        hold = max(len(k) for k in self.f.back) - 1
        corte = max(0, len(self.buf) - hold)
        for m in rx.finditer(self.buf):                               # no cortar un sustituto completo por la mitad
            if m.start() < corte < m.end():
                corte = m.start()
                break
        # tampoco dentro de un prefijo parcial de sustituto al final del buffer
        out, self.buf = self.buf[:corte], self.buf[corte:]
        return self.f.restore(out)

    def flush(self) -> str:
        out, self.buf = self.buf, ""
        return self.f.restore(out)
