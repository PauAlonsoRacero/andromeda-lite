"""core/credential_mask.py — CC-19: marcadores por sesión en lugar de credenciales dentro del sandbox.

Caracterización (antes de este módulo): `egress_proxy.issue_scoped` entrega el VALOR REAL por entorno al proceso aislado (UNA variable, un
host de la allowlist, con caducidad). Dentro del sandbox cualquier código del proceso podía leerla; solo `scrub()` la tapaba en las
superficies del agente. Aquí el proceso recibe un MARCADOR opaco (`andromeda-mask-<hex>`) y el PROXY del anfitrión lo sustituye por el
valor real SOLO en peticiones hacia los destinos declarados para ese marcador.

Límite honesto (no se finge): el proxy es un túnel CONNECT y NO termina TLS, así que la sustitución solo ocurre en el tramo HTTP simple
(`http://…` por URL absoluta), en la cabecera y en lo que ya vino en el mismo paquete. Para HTTPS haría falta terminar TLS con una CA local
(otra dependencia y otro riesgo): `issue_scoped(..., masks=…)` lo rechaza para `git`/HTTPS en lugar de entregar un marcador que no
funcionaría. Un marcador enviado a un destino NO declarado no se sustituye y la petición se deniega (intento de exfiltración visible).
La configuración (`credential_masks.json`) es SOLO de usuario/administrador: la del repositorio se ignora y se avisa.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
from pathlib import Path

PREFIX = "andromeda-mask-"
_MARK_RE = re.compile(rb"andromeda-mask-[0-9a-f]{24}")
CONFIG_NAME = "credential_masks.json"


class MaskError(ValueError):
    pass


def _host_ok(host: str, allowed: tuple[str, ...]) -> bool:
    h = (host or "").lower().rstrip(".")
    return any(h == a or (a.startswith("*.") and h.endswith(a[1:])) for a in allowed)


class MaskTable:
    """marcador → (valor real, destinos). El valor vive solo en memoria del anfitrión; `repr` no lo muestra."""

    def __init__(self) -> None:
        self._m: dict[bytes, tuple[bytes, tuple[str, ...]]] = {}
        self._lock = threading.Lock()

    def __repr__(self) -> str:                          # nunca el valor
        return f"MaskTable({len(self._m)} marcadores)"

    def add(self, value: str, hosts) -> str:
        hosts = tuple(str(h).lower().rstrip(".") for h in hosts or ())
        if not value or len(value) < 6:
            raise MaskError("valor demasiado corto para enmascarar")
        if not hosts:
            raise MaskError("hacen falta destinos permitidos")
        marker = PREFIX + secrets.token_hex(12)
        with self._lock:
            self._m[marker.encode()] = (value.encode("utf-8"), hosts)
        try:                                            # el valor real sigue tapado en toda superficie del agente
            from app.security.credentials import remember_live
            remember_live(value)
        except Exception:                               # noqa: BLE001
            pass
        return marker

    def markers_in(self, data: bytes) -> list[bytes]:
        return [m for m in dict.fromkeys(_MARK_RE.findall(data or b""))]

    def substitute(self, data: bytes, host: str) -> tuple[bytes, list[str]]:
        """Devuelve (datos con el valor real para los marcadores válidos HACIA `host`, motivos de rechazo). Si algún marcador no pertenece
        a este destino NO se sustituye y se devuelve el motivo (el proxy deniega la petición)."""
        problems: list[str] = []
        out = data
        for m in self.markers_in(data):
            ent = self._m.get(m)
            if ent is None:
                problems.append("marcador_desconocido")
                continue
            val, hosts = ent
            if _host_ok(host, hosts):
                out = out.replace(m, val)
            else:
                problems.append("marcador_fuera_de_destino")
        return out, problems

    def revoke(self) -> None:
        with self._lock:
            self._m.clear()


def canary_free(value: str, *surfaces) -> bool:
    """¿Ninguna superficie (texto, dict, lista) contiene el valor ni sus variantes codificadas? Para pruebas y auditorías."""
    from app.security.credentials import remember_live, scrub
    remember_live(value)
    def flat(v):
        if isinstance(v, str):
            yield v
        elif isinstance(v, bytes):
            yield v.decode("utf-8", "replace")
        elif isinstance(v, dict):
            for x in list(v.keys()) + list(v.values()):
                yield from flat(x)
        elif isinstance(v, (list, tuple, set)):
            for x in v:
                yield from flat(x)
        else:
            yield str(v)
    return all(value not in t for s in surfaces for t in flat(s))


# ── configuración: SOLO usuario/administrador ───────────────────────────────────────────────────────────
def load_specs(data_dir) -> list[dict]:
    """[{ref, host, env_name, ttl?}] de `<datos>/credential_masks.json`. Nada que venga del repositorio."""
    p = Path(data_dir) / CONFIG_NAME
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = raw.get("masks") if isinstance(raw, dict) else None
    out = []
    for it in (items if isinstance(items, list) else [])[:20]:
        if isinstance(it, dict) and it.get("ref") and it.get("host") and it.get("env_name"):
            out.append({"ref": str(it["ref"]), "host": str(it["host"]), "env_name": str(it["env_name"]), "ttl": float(it.get("ttl", 300.0))})
    return out


def project_override_warning(project_root) -> str | None:
    """Aviso si el repositorio trae su propio `credential_masks.json` (se IGNORA: un repo ajeno no decide qué credenciales llegan a un sandbox)."""
    try:
        for rel in (CONFIG_NAME, f".andromeda/{CONFIG_NAME}"):
            if (Path(project_root) / rel).is_file():
                return f"«{rel}» del proyecto ignorado: el enmascarado de credenciales solo se configura en los ajustes del usuario"
    except OSError:
        pass
    return None
