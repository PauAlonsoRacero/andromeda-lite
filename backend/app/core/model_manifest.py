"""core/model_manifest.py — cadena de suministro de modelos descargados (Adenda 4, IN-06).

Manifiesto por modelo (origen, repositorio, cuantización, SHA-256, tamaño, licencia declarada, fecha) en
`<datos>/models_supply/manifest.json`. Comprobaciones: formato sin ejecución de código (GGUF/safetensors; pickle y afines se rechazan
por contenido, no solo por extensión), `trust_remote_code` rechazado, hash comprobado al cargar, modo sin red = solo caché, aviso de
licencia. Todo lo recibido (nombres, licencias, configuraciones) es no confiable: se normaliza y se acota.

Autónomo: no importa nada de Ollama ni del catálogo. La integración con la descarga (IN-01 / `model_pulls.start(on_success=…)`) es cableado
pendiente: llamar a `register_local(...)` con el fichero descargado.
Límite honesto: la licencia es la DECLARADA por quien registra/descarga; aquí no se verifica contra el origen.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

SAFE_EXT = {".gguf": "gguf", ".safetensors": "safetensors"}
UNSAFE_EXT = {".pt": "pickle", ".pth": "pickle", ".bin": "pickle", ".pkl": "pickle", ".pickle": "pickle", ".ckpt": "pickle",
              ".joblib": "pickle", ".npy": "pickle", ".npz": "pickle", ".h5": "hdf5-lambda", ".keras": "keras-lambda", ".dill": "pickle"}
REMOTE_CODE_FILES = re.compile(r"^(modeling_|configuration_|tokenization_|processing_)[\w.-]*\.py$|^custom_.*\.py$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}$")
ORIGINS = ("ollama", "huggingface", "url", "local")
MAX_FIELD = 200

# Licencias: «ok» = uso general permisivo; «review» = condiciones propias o restricciones (leerlas); lo demás/desconocido → «unknown».
_OK = {"apache-2.0", "mit", "bsd-2-clause", "bsd-3-clause", "isc", "cc0-1.0", "cc-by-4.0", "unlicense", "mpl-2.0"}
_REVIEW_HINTS = ("llama", "gemma", "nc", "non-commercial", "noncommercial", "research", "openrail", "rail", "other", "custom", "proprietary",
                 "community", "gpl", "agpl", "cc-by-sa", "qwen", "deepseek", "tongyi")


@dataclass
class Entry:
    name: str
    origin: str = "local"
    repo: str = ""
    quant: str = ""
    sha256: str = ""
    size: int = 0
    license: str = ""
    format: str = ""
    path: str = ""
    date: str = ""
    license_ack: bool = False
    notes: list = field(default_factory=list)


def _clip(v, n=MAX_FIELD) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(v or ""))[:n].strip()


def sha256_file(path, chunk: int = 4 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def sniff_format(path) -> str:
    """Formato REAL por contenido: gguf | safetensors | pickle | zip | unknown. Un `.gguf` que empieza como pickle es pickle."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return "unknown"
    if head[:4] == b"GGUF":
        return "gguf"
    if head[:2] in (b"PK",) or head[:4] == b"PK\x03\x04":
        return "zip"                                       # torch.save moderno es un zip con pickle dentro
    if len(head) >= 2 and head[0] == 0x80 and head[1] in range(2, 6):
        return "pickle"                                    # protocolo 2-5
    if len(head) >= 9:
        n = int.from_bytes(head[:8], "little")
        if 2 <= n <= 100 * 1024 * 1024 and head[8:9] == b"{":
            return "safetensors"
    return "unknown"


def check_format(path, declared_name: str = "") -> dict:
    """{allowed, format, reasons}. Permitido solo si el CONTENIDO es gguf/safetensors y la extensión no lo contradice."""
    p = Path(path)
    real = sniff_format(p)
    ext = (Path(declared_name).suffix or p.suffix).lower()
    reasons: list[str] = []
    if ext in UNSAFE_EXT:
        reasons.append(f"formato «{ext}» con deserialización insegura ({UNSAFE_EXT[ext]}): puede ejecutar código al cargarse")
    if real in ("pickle", "zip"):
        reasons.append(f"el contenido es {real} (deserialización insegura), aunque la extensión diga «{ext or 'ninguna'}»")
    if real == "unknown" and ext not in SAFE_EXT:
        reasons.append("formato no reconocido: solo se admiten GGUF y safetensors")
    if real == "unknown" and ext in SAFE_EXT:
        reasons.append(f"el contenido no es un {SAFE_EXT[ext].upper()} válido (cabecera incorrecta)")
    if real in SAFE_EXT.values() and ext in SAFE_EXT and SAFE_EXT[ext] != real:
        reasons.append(f"la extensión «{ext}» no coincide con el contenido ({real})")
    return {"allowed": not reasons and real in ("gguf", "safetensors"), "format": real, "reasons": reasons}


def check_remote_code(config: dict | None = None, files: list | None = None) -> dict:
    """¿El repositorio exige ejecutar código propio (`trust_remote_code`)? Mira `auto_map` del config.json y ficheros .py de modelado."""
    reasons: list[str] = []
    cfg = config if isinstance(config, dict) else {}
    if cfg.get("auto_map"):
        reasons.append("config.json declara `auto_map`: el modelo necesita código propio (trust_remote_code)")
    if cfg.get("trust_remote_code") is True:
        reasons.append("el modelo pide `trust_remote_code`")
    for f in files or []:
        b = os.path.basename(str(f))
        if REMOTE_CODE_FILES.match(b):
            reasons.append(f"incluye código Python de modelado ({b})")
    return {"requires_remote_code": bool(reasons), "reasons": reasons}


def license_notice(lic: str) -> dict:
    """Aviso de licencia (declarada). level: ok | review | unknown."""
    s = _clip(lic, 80).lower()
    if not s or s in ("unknown", "none", "n/a"):
        return {"level": "unknown", "text": "Licencia no declarada: no se sabe si puedes usar el modelo para tu caso. Averígualo antes de usarlo."}
    if s in _OK:
        return {"level": "ok", "text": f"Licencia declarada: {s} (uso general permisivo)."}
    if any(h in s for h in _REVIEW_HINTS):
        return {"level": "review", "text": f"Licencia declarada «{s}»: tiene condiciones propias o restricciones (uso comercial, atribución, redistribución). Léela."}
    return {"level": "unknown", "text": f"Licencia declarada «{s}» no reconocida: revísala antes de usar el modelo."}


def preview_add(path, *, name: str = "", origin: str = "local", license: str = "", config: dict | None = None, files: list | None = None,
                policy: dict | None = None) -> dict:
    """Vista previa de añadir un modelo: qué se registraría y por qué se rechazaría. No escribe nada. Ninguna opción de `policy` abre
    formatos inseguros ni código remoto: la política por defecto es la única (no hay interruptor en la interfaz)."""
    del policy
    p = Path(path)
    reasons: list[str] = []
    if not p.is_file():
        return {"allowed": False, "reasons": ["el fichero no existe"], "format": "unknown", "license": license_notice(license)}
    fmt = check_format(p, name or p.name)
    reasons += fmt["reasons"]
    rc = check_remote_code(config, files)
    if rc["requires_remote_code"]:
        reasons += ["requiere código remoto (rechazado por defecto): " + r for r in rc["reasons"]]
    if origin not in ORIGINS:
        reasons.append(f"origen «{_clip(origin, 30)}» no admitido")
    return {"allowed": not reasons, "reasons": reasons, "format": fmt["format"], "size": p.stat().st_size, "license": license_notice(license)}


class Manifest:
    """Registro en disco. Escritura atómica; un solo hilo a la vez."""

    def __init__(self, data_dir) -> None:
        self.dir = Path(data_dir) / "models_supply"
        self.file = self.dir / "manifest.json"
        self._lock = threading.Lock()

    def _load(self) -> dict:
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) and isinstance(d.get("models"), dict) else {"version": 1, "models": {}}
        except (OSError, ValueError):
            return {"version": 1, "models": {}}

    def _save(self, d: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_json
        atomic_write_json(self.file, d, ensure_ascii=False, indent=1)

    def list(self) -> list[dict]:
        with self._lock:
            out = []
            for e in self._load()["models"].values():
                x = dict(e)
                x["license_notice"] = license_notice(x.get("license", ""))
                out.append(x)
            return sorted(out, key=lambda e: e.get("name", ""))

    def get(self, name: str) -> dict | None:
        with self._lock:
            e = self._load()["models"].get(name)
            return dict(e) if e else None

    def remove(self, name: str) -> bool:
        """Quita el registro (reversión). No borra el fichero del modelo."""
        with self._lock:
            d = self._load()
            if d["models"].pop(name, None) is None:
                return False
            self._save(d)
            return True

    def register_local(self, path, *, name: str, origin: str = "local", repo: str = "", quant: str = "", license: str = "",
                       config: dict | None = None, files: list | None = None, license_ack: bool = False,
                       expected_sha256: str = "") -> dict:
        """Calcula SHA-256 y tamaño del fichero y lo registra. Lanza ValueError con el motivo si la vista previa lo rechaza.
        `expected_sha256` (p. ej. el publicado por el origen) se compara y, si no coincide, se rechaza. El aviso de licencia queda en la
        respuesta; `license_ack` solo registra que el usuario lo vio."""
        if not _NAME.match(str(name or "")):
            raise ValueError("nombre de modelo no válido")
        pv = preview_add(path, name=name, origin=origin, license=license, config=config, files=files)
        if not pv["allowed"]:
            raise ValueError("modelo rechazado: " + "; ".join(pv["reasons"]))
        digest = sha256_file(path)
        if expected_sha256:
            exp = str(expected_sha256).strip().lower()
            if not _HEX64.match(exp):
                raise ValueError("sha256 esperado no válido")
            if exp != digest:
                raise ValueError("el SHA-256 del fichero no coincide con el publicado: descarga corrupta o manipulada")
        e = Entry(name=name, origin=origin, repo=_clip(repo), quant=_clip(quant, 40), sha256=digest, size=Path(path).stat().st_size,
                  license=_clip(license, 80), format=pv["format"], path=str(Path(path).resolve()),
                  date=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()), license_ack=bool(license_ack))
        with self._lock:
            d = self._load()
            d["models"][name] = asdict(e)
            self._save(d)
        out = asdict(e)
        out["license_notice"] = pv["license"]
        return out

    def verify(self, name: str, *, offline: bool | None = None) -> dict:
        """Comprobación al CARGAR: existe, tamaño, formato por contenido y SHA-256 completo. {ok, status, reason}.
        status: ok | unknown_model | missing | size_mismatch | hash_mismatch | format_rejected."""
        e = self.get(name)
        if e is None:
            return {"ok": False, "status": "unknown_model", "reason": "modelo sin manifiesto: no se carga"}
        p = Path(e.get("path", ""))
        if not p.is_file():
            why = "el fichero no está en la caché local" + (" y el modo sin red impide descargarlo" if _offline(offline) else "")
            return {"ok": False, "status": "missing", "reason": why}
        if p.stat().st_size != int(e.get("size", -1)):
            return {"ok": False, "status": "size_mismatch", "reason": "el tamaño no coincide con el manifiesto"}
        fmt = check_format(p, p.name)
        if not fmt["allowed"]:
            return {"ok": False, "status": "format_rejected", "reason": "; ".join(fmt["reasons"])}
        if sha256_file(p) != e.get("sha256"):
            return {"ok": False, "status": "hash_mismatch", "reason": "el SHA-256 no coincide con el manifiesto: fichero alterado"}
        return {"ok": True, "status": "ok", "reason": "", "path": str(p), "size": e["size"]}


def _offline(offline: bool | None) -> bool:
    if offline is not None:
        return bool(offline)
    try:
        from app.security.netpolicy import policy
        return bool(policy.offline())
    except Exception:                                         # noqa: BLE001
        return False


def plan_fetch(origin: str, *, offline: bool | None = None, cached: bool = False) -> dict:
    """¿Se puede traer un modelo de `origin`? Con «Sin red» solo si ya está en caché (`cached=True`): nunca se intenta descargar."""
    if _offline(offline):
        return {"allowed": bool(cached), "source": "cache" if cached else "none",
                "reason": "" if cached else "Modo «Sin red»: solo se usa la caché local y el modelo no está en ella."}
    return {"allowed": True, "source": "cache" if cached else "network", "reason": ""}


# ── Cableado con la descarga (model_pulls on_success): registra el blob GGUF que dejó `ollama pull` ──────────────────────────
def ollama_blob_path(model_name: str, models_dir=None) -> Path | None:
    """Ruta del blob del modelo (capa `application/vnd.ollama.image.model`) en la carpeta local de Ollama; None si no está
    (Ollama remoto, nombre raro, manifiesto ilegible). Nunca lanza."""
    try:
        name = str(model_name or "").strip()
        base = Path(models_dir or os.environ.get("OLLAMA_MODELS") or (Path.home() / ".ollama" / "models"))
        ref, _, tag = name.rpartition(":") if ":" in name.rsplit("/", 1)[-1] else (name, "", "latest")
        parts = ref.split("/")
        if "." in parts[0] and len(parts) > 1:
            host, rest = parts[0], parts[1:]
        else:
            host, rest = "registry.ollama.ai", (parts if len(parts) > 1 else ["library", *parts])
        if not all(re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", x) for x in [host, *rest, tag or "latest"]):
            return None
        mf = json.loads((base / "manifests" / host / Path(*rest) / (tag or "latest")).read_text(encoding="utf-8"))
        for layer in mf.get("layers") or []:
            if layer.get("mediaType") == "application/vnd.ollama.image.model" and re.match(r"^sha256:[0-9a-f]{64}$", str(layer.get("digest"))):
                blob = base / "blobs" / str(layer["digest"]).replace(":", "-")
                return blob if blob.is_file() else None
    except Exception:                                    # noqa: BLE001
        return None
    return None


def register_ollama_pull(manifest: "Manifest", model_name: str, models_dir=None) -> dict | None:
    """Registra en el manifiesto el modelo recién descargado (origen «ollama»; el digest del blob es su SHA-256 y se comprueba).
    None si no se puede localizar el fichero o se rechaza: una descarga correcta nunca falla por el registro."""
    blob = ollama_blob_path(model_name, models_dir)
    if blob is None:
        return None
    try:
        return manifest.register_local(blob, name=model_name, origin="ollama", repo=model_name, expected_sha256=blob.name.split("-", 1)[-1])
    except (ValueError, OSError):
        return None
