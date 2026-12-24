"""egress_bridge.py — AND-71: puente de salida. Cada escritura que puede cruzar el límite del aislamiento (carpeta sincronizada o
compartida, artefacto exportado) pasa por aquí: identidad (proyecto), ámbito, límites y auditoría.

Controles (todos fallan cerrado; el resultado es allow | ask | deny):
  · escaneo de secretos del contenido (share.redact + hooks + credenciales vivas + nombre de archivo) en canales «sync»/«shared»/«export»
    → deny; en el canal local solo se audita (un `.env` en el proyecto es legítimo).
  · bit ejecutable: en canales de salida se quita +x tras escribir; crear contenido ejecutable (shebang, ELF, PE, Mach-O o extensión
    ejecutable) en esos canales exige aprobación.
  · exportaciones: tope de tamaño y lista de tipos permitidos.
  · barrera de autoprotección: política del proyecto, datos de Andromeda y carpetas `.andromeda` solo se modifican con una
    aprobación emitida FUERA de la sesión del agente (`grant()`, que no es una herramienta ni está en ninguna ruta del agente).
  · directorio compartido entre proyectos: cada archivo queda a nombre del proyecto que lo escribió; otro proyecto no lo lee ni lo pisa.

Interruptores (entorno):
  ANDROMEDA_EGRESS=enforce (por defecto) | audit (registra y deja pasar) | off (apagado explícito)
  ANDROMEDA_EGRESS_MAX_BYTES (por defecto 25 MiB) · ANDROMEDA_EGRESS_EXPORT_TYPES (extensiones separadas por comas)
  ANDROMEDA_SHARED_DIRS (carpetas compartidas adicionales, separadas por os.pathsep)
Nunca se registra el contenido ni los valores hallados: solo hash, tamaño y tipos.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_MAX_BYTES = 25 << 20
DEFAULT_EXPORT_TYPES = (".md", ".txt", ".csv", ".json", ".pdf", ".docx", ".xlsx", ".pptx", ".png", ".jpg", ".jpeg", ".svg", ".html", ".zip",
                        ".gif", ".webp", ".log", ".yaml", ".yml", ".toml", ".xml", ".css", ".js", ".ts", ".jsx", ".tsx", ".rst", ".ini", ".sql", ".ipynb", ".tex", ".rtf", ".odt", ".ods", ".odp", ".excalidraw", ".d2", ".parquet")   # texto/imagen/ofimática pasivos; los ejecutables se tratan aparte (EXEC_EXTENSIONS)
EXEC_EXTENSIONS = (".sh", ".bash", ".zsh", ".command", ".bat", ".cmd", ".ps1", ".exe", ".dll", ".msi", ".app", ".scr", ".com", ".jar", ".py", ".pl", ".rb")
_EXEC_MAGIC = (b"#!", b"\x7fELF", b"MZ", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf")
_OUT_CHANNELS = ("sync", "shared", "export")
_SECRET_KINDS = {"clave_api", "clave_privada", "jwt", "credencial", "bearer"}
_PROTECTED_NAMES = ("policies.json",)
_PROTECTED_DATA_FILES = ("policies.json", "settings.json", "config.json", "permissions.json", "mcp_audit.jsonl", "egress_audit.jsonl",
                         "egress_owners.json", "security.json", "policy.yaml", "hooks.json", "trust.json", "isolation_profiles.json",
                         "mcp_state.json", "mcp_imported.json", "mcp_tool_classes.json", "mcp_tasks.json", "accounts.json",
                         "runtime.json", "share_key.pem", "audit.chain.jsonl", "secrets.json", "mcp_secrets.json")           # archivos de seguridad en la carpeta de datos (no toda la carpeta: ahí viven proyectos de prueba)
_PROTECTED_SEGMENTS = (".andromeda",)
_GRANT_TTL_S = 600


class EgressBlocked(Exception):
    """La salida no se ha producido. `decision` explica por qué (sin valores sensibles)."""

    def __init__(self, decision: "Decision") -> None:
        super().__init__("; ".join(decision.reasons) or decision.action)
        self.decision = decision


@dataclass
class Decision:
    action: str = "allow"                       # allow | ask | deny
    reasons: list[str] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)
    channel: str = "local"

    def worse(self, action: str, reason: str, kind: str = "") -> None:
        order = {"allow": 0, "ask": 1, "deny": 2}
        if order[action] > order[self.action]:
            self.action = action
        self.reasons.append(reason)
        if kind and kind not in self.kinds:
            self.kinds.append(kind)


def mode() -> str:
    v = os.environ.get("ANDROMEDA_EGRESS", "enforce").strip().lower()
    return v if v in ("enforce", "audit", "off") else "enforce"      # valor raro → el seguro


def max_bytes() -> int:
    try:
        n = int(os.environ.get("ANDROMEDA_EGRESS_MAX_BYTES", "") or DEFAULT_MAX_BYTES)
        return n if n > 0 else DEFAULT_MAX_BYTES
    except ValueError:
        return DEFAULT_MAX_BYTES


def export_types() -> tuple[str, ...]:
    raw = os.environ.get("ANDROMEDA_EGRESS_EXPORT_TYPES", "").strip()
    if not raw:
        return DEFAULT_EXPORT_TYPES
    return tuple(("." + t.strip().lower().lstrip(".")) for t in raw.split(",") if t.strip())


def _real(p) -> Path:
    return Path(os.path.realpath(str(p)))


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def scan_secrets(text: str, name: str = "") -> list[str]:
    """Tipos de secreto hallados (nunca el valor)."""
    kinds: list[str] = []
    try:
        from app.security.redact import find
        kinds += [f.kind for f in find(text) if f.kind in _SECRET_KINDS]
    except Exception:                                   # noqa: BLE001 — sin redactor se sigue con el resto
        pass
    try:
        from app.core.hooks import _SECRETO
        if _SECRETO.search(text) and "clave_api" not in kinds:
            kinds.append("clave_api")
    except Exception:                                   # noqa: BLE001
        pass
    try:
        from app.security.credentials import scrub
        if scrub(text) != text:
            kinds.append("credencial_viva")
    except Exception:                                   # noqa: BLE001
        pass
    if name:
        from app.security.sensitive_paths import is_secret_name
        if is_secret_name(name):
            kinds.append("nombre_secreto")
    return list(dict.fromkeys(kinds))


def is_executable_payload(name: str, data: bytes) -> bool:
    return str(name).lower().endswith(EXEC_EXTENSIONS) or data[:4].startswith(_EXEC_MAGIC)


class EgressBridge:
    def __init__(self, data_dir: Path | str | None = None) -> None:
        self._data_dir = Path(data_dir) if data_dir else None
        self._grants: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    # ── infraestructura ────────────────────────────────────────────────────
    @property
    def data_dir(self) -> Path:
        if self._data_dir is not None:
            return self._data_dir
        from app.platform_support.paths import data_dir
        return data_dir()

    def _audit(self, channel: str, target: Path, data: bytes, d: Decision, project: str, ok: bool) -> None:
        try:
            from app.platform_support.audit import AuditLog
            AuditLog(self.data_dir, "egress_audit.jsonl").record(
                "egress", channel, {"path": str(target), "project": project, "sha256": hashlib.sha256(data).hexdigest()},
                0.0, ok, len(data), action=d.action, kinds=d.kinds, reasons=d.reasons)
        except Exception:                               # noqa: BLE001 — auditar nunca rompe la escritura; queda en el registro técnico
            logger.warning("egress: no se pudo auditar %s", channel)

    def shared_dirs(self) -> list[Path]:
        raw = os.environ.get("ANDROMEDA_SHARED_DIRS", "")
        return [_real(x) for x in raw.split(os.pathsep) if x.strip()]

    def channel_for(self, target: Path) -> str:
        from app.core.workspace import sync_provider
        t = _real(target)
        if any(_inside(t, s) for s in self.shared_dirs()):
            return "shared"
        return "sync" if sync_provider(t) else "local"

    # ── barrera de autoprotección ──────────────────────────────────────────
    def protected_reason(self, target) -> str | None:
        """Motivo si `target` es política/configuración/datos de seguridad propios de Andromeda (sin aprobación externa no se tocan)."""
        t = _real(target)
        try:
            dd = _real(self.data_dir)
            if _inside(t, dd):
                rel = t.relative_to(dd).parts
                if rel and ((len(rel) == 1 and rel[0].casefold() in _PROTECTED_DATA_FILES) or rel[0].casefold().startswith("memory")):
                    return "política, memoria o configuración de seguridad de Andromeda: solo se cambian con aprobación humana externa a la sesión"
        except OSError:
            pass
        import unicodedata                                        # auditoría 3-dic #13: macOS/Windows no distinguen mayúsculas
        _f = lambda x: unicodedata.normalize("NFC", x).casefold().rstrip(". ")   # noqa: E731
        if _f(t.name) in _PROTECTED_NAMES or any(_f(seg) in _PROTECTED_SEGMENTS for seg in t.parts):
            return "política/configuración de seguridad de Andromeda: requiere aprobación humana externa a la sesión"
        return None

    # ── aprobaciones (las emite un humano fuera de la sesión del agente; no es herramienta) ───
    def grant(self, target, data: bytes) -> str:
        return self.grant_hash(target, hashlib.sha256(data).hexdigest())

    def grant_hash(self, target, sha256_hex: str) -> str:
        """Token de UN solo uso ligado a ruta real + hash del contenido (caduca a los `_GRANT_TTL_S` s). Lo emite la ruta humana
        `routes/egress.py`; no es una herramienta del agente. Queda auditado (sin contenido)."""
        h = str(sha256_hex or "").strip().lower()
        if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
            raise ValueError("hash no válido")
        tok = secrets.token_urlsafe(16)
        with self._lock:
            now = time.time()
            self._grants = {k: v for k, v in self._grants.items() if v[1] >= now}      # caducados fuera
            self._grants[tok] = (str(_real(target)) + "|" + h, now + _GRANT_TTL_S)
        self._audit("grant", Path(target), b"", Decision("allow", ["aprobación humana emitida (un solo uso)"], [], "grant"),
                    "", True)
        return tok

    @staticmethod
    def _key(target, data: bytes) -> str:
        return str(_real(target)) + "|" + hashlib.sha256(data).hexdigest()

    def _consume(self, token: str | None, target, data: bytes) -> bool:
        if not token:
            return False
        with self._lock:
            ent = self._grants.pop(token, None)
        return bool(ent and ent[1] >= time.time() and ent[0] == self._key(target, data))

    # ── propiedad de archivos en canales compartidos ───────────────────────
    def _ledger_path(self) -> Path:
        return self.data_dir / "egress_owners.json"

    def _ledger(self) -> dict:
        try:
            d = json.loads(self._ledger_path().read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def owner_of(self, target) -> str | None:
        return self._ledger().get(str(_real(target)))

    def _record_owner(self, target, project: str) -> None:
        d = self._ledger()
        d[str(_real(target))] = project
        from app.platform_support.fsutil import atomic_write_text
        self._ledger_path().parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self._ledger_path(), json.dumps(d, ensure_ascii=False, indent=1))

    def check_read_shared(self, target, project: str) -> None:
        """Un proyecto no lee lo que dejó otro en un canal compartido."""
        if mode() == "off":
            return
        own = self.owner_of(target)
        if own and own != project:
            d = Decision("deny", ["el archivo pertenece a otro proyecto: no se pasan datos entre proyectos por una carpeta compartida"],
                         ["otro_proyecto"], self.channel_for(Path(target)))
            self._audit("read", Path(target), b"", d, project, False)
            if mode() == "enforce":
                raise EgressBlocked(d)

    # ── evaluación ─────────────────────────────────────────────────────────
    def evaluate(self, target, data: bytes, *, project: str = "", export: bool = False, approval: str | None = None,
                 types: bool = True, allow_secrets: bool = False) -> Decision:
        t = Path(target)
        ch = "export" if export else self.channel_for(t)
        d = Decision(channel=ch)
        name = t.name
        if (why := self.protected_reason(t)):
            if not self._consume(approval, t, data):
                d.worse("ask", why, "autoproteccion")
        if len(data) > max_bytes() and ch != "local":
            d.worse("deny", f"supera el tope de {max_bytes()} bytes para salir del proyecto", "tamano")
        if export and types and t.suffix.lower() not in export_types():
            d.worse("deny", f"tipo «{t.suffix or 'sin extensión'}» no permitido en exportaciones", "tipo")
        try:
            texto = data.decode("utf-8", "ignore") if len(data) <= max_bytes() else ""
        except Exception:                               # noqa: BLE001
            texto = ""
        kinds = scan_secrets(texto, name)
        if kinds:
            d.kinds += [k for k in kinds if k not in d.kinds]
            if allow_secrets:
                d.reasons.append("secreto detectado y confirmado de forma explícita por el usuario en la exportación (queda auditado)")
            elif ch in _OUT_CHANNELS:
                d.worse("deny", "el contenido parece contener un secreto y la salida es una carpeta sincronizada/compartida/exportada")
            else:
                d.reasons.append("secreto detectado en escritura local (solo auditado)")
        if ch in _OUT_CHANNELS and is_executable_payload(name, data) and not self._consume(approval, t, data):
            d.worse("ask", "archivo ejecutable en una salida: requiere aprobación", "ejecutable")
        if ch in _OUT_CHANNELS and project:
            own = self.owner_of(t)
            if own and own != project:
                d.worse("deny", "el archivo pertenece a otro proyecto: no se pasan datos entre proyectos por una carpeta compartida", "otro_proyecto")
        return d

    def guard_write(self, root, target, data: bytes, *, project: str = "", approval: str | None = None, export: bool = False,
                    types: bool = True, allow_secrets: bool = False) -> Decision:
        """Evalúa y audita; lanza EgressBlocked si no procede (modo enforce). Llamar ANTES de escribir."""
        if mode() == "off":
            return Decision()
        project = project or str(_real(root))
        d = self.evaluate(target, data, project=project, export=export, approval=approval, types=types, allow_secrets=allow_secrets)
        if d.action != "allow" or d.kinds or d.channel != "local":
            self._audit(d.channel, Path(target), data, d, project, d.action == "allow")
        if d.action != "allow" and mode() == "enforce":
            raise EgressBlocked(d)
        return d

    def after_write(self, root, target, decision: Decision, *, project: str = "") -> None:
        """Tras escribir en un canal de salida: quita +x y fija el propietario."""
        if mode() == "off" or decision.channel not in _OUT_CHANNELS:
            return
        t = Path(target)
        try:
            if os.name != "nt":
                m = t.stat().st_mode & 0o7777
                if m & 0o111:
                    os.chmod(t, m & ~0o111)
            self._record_owner(t, project or str(_real(root)))
        except OSError:
            logger.warning("egress: no se pudo ajustar permisos/propietario")

    # ── descargas que no pasan por disco (respuesta HTTP, paquete en memoria) ─────────────────────────
    def virtual_target(self, name: str) -> Path:
        """Ruta ficticia (carpeta `exports` de los datos) para evaluar una descarga que no se escribe aquí: solo cuenta el nombre."""
        base = os.path.basename(str(name).replace("\\", "/")) or "export"
        return self.data_dir / "exports" / base

    def guard_download(self, name: str, data: bytes, *, project: str = "", parts: dict | None = None,
                       approval: str | None = None, allow_secrets: bool = False) -> Decision:
        """Descarga/exportación servida por HTTP o empaquetada: evalúa el archivo final (tamaño, tipo, secretos, ejecutable) y, si es
        un paquete, también cada pieza (secretos y ejecutables; el tipo solo importa en el archivo final). Lanza EgressBlocked."""
        pj = project or "export"
        if parts is None:
            return self.guard_write(pj, self.virtual_target(name), data, project=pj, approval=approval, export=True,
                                    allow_secrets=allow_secrets)
        # Paquete (zip/cifrado): el contenedor comprimido no se escanea (bytes opacos); sí su tamaño y tipo, y cada pieza en claro.
        d = self.guard_write(pj, self.virtual_target(name), b"", project=pj, approval=approval, export=True)
        if len(data) > max_bytes() and mode() != "off":
            big = Decision("deny", [f"supera el tope de {max_bytes()} bytes para salir del proyecto"], ["tamano"], "export")
            self._audit("export", self.virtual_target(name), b"", big, pj, False)
            if mode() == "enforce":
                raise EgressBlocked(big)
        for pn, pd in parts.items():
            self.guard_write(pj, self.virtual_target(pn), pd, project=pj, approval=approval, export=True, types=False,
                             allow_secrets=allow_secrets)
        return d

    # ── exportación a un directorio fuera del proyecto ─────────────────────
    def export(self, dest_dir, name: str, data: bytes, *, project: str, approval: str | None = None) -> Path:
        """Escribe un artefacto en `dest_dir` (carpeta sincronizada/compartida/de exportación) pasando por el puente."""
        if "/" in name or "\\" in name or name in ("", ".", ".."):
            raise EgressBlocked(Decision("deny", ["nombre de archivo no válido"], [], "export"))
        dest = Path(dest_dir)
        target = dest / name
        d = self.guard_write(project, target, data, project=project, approval=approval, export=True)
        dest.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_bytes
        atomic_write_bytes(target, data, mode=0o644)
        self.after_write(project, target, d, project=project)
        return target


def http_error(exc: EgressBlocked) -> tuple[int, dict]:
    """(código HTTP, cuerpo JSON) para una salida bloqueada: claves de error ya existentes; sin valores ni contenido."""
    d = exc.decision
    solo_tamano = d.kinds == ["tamano"]
    return (413 if solo_tamano else 403), {"error_key": "err.body_too_large" if solo_tamano else "err.files_policy",
                                           "action": d.action, "kinds": list(d.kinds), "reasons": list(d.reasons)}


_BRIDGE = EgressBridge()


def bridge() -> EgressBridge:
    return _BRIDGE
