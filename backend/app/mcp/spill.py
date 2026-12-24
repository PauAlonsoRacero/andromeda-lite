"""
spill.py — Salidas grandes de herramientas fuera del contexto (Fase 13 · H5).

Si una herramienta devuelve más de `limit_chars`, el resultado completo se guarda en `<workspace>/.andromeda/tool-output/<id>.txt`
y al modelo se le da un resumen (tamaño, primeras líneas) y la ruta; puede leer tramos con `read_file(path, offset, limit)`.
Es la versión local, sin sandbox de código, de «los datos intermedios no pasan por el modelo». El texto sigue siendo DATO externo.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path

from app.security.redact import redact_secrets as redact_secrets

# ≈ 3 000 tokens (4 car./token, estimación) para modelos pequeños; más margen para grandes.
LIMIT_BY_BAND = {"small": 8000, "mid": 12000, "large": 20000}
HEAD_LINES = 25
HEAD_CHARS = 1800
RETENTION_DAYS = 7                # los archivos guardados más viejos se purgan
MAX_DIR_BYTES = 50 * 1024 * 1024  # tope del directorio; se borran primero los más antiguos

def _raw_enabled() -> bool:
    return os.environ.get("ANDROMEDA_SPILL_RAW", "").strip().lower() in {"1", "true", "yes", "si", "sí"}



def purge(d: Path, *, now: float | None = None, days: int = RETENTION_DAYS, max_bytes: int = MAX_DIR_BYTES,
          pattern: str = "*.txt") -> int:
    """Borra por edad y luego por tamaño (más antiguos primero). Devuelve cuántos archivos borró. Nunca lanza."""
    removed = 0
    try:
        now = now or time.time()
        files = sorted((f for f in d.glob(pattern) if f.is_file() and not f.is_symlink()), key=lambda f: f.stat().st_mtime)
        for f in list(files):
            if now - f.stat().st_mtime > days * 86400:
                f.unlink(missing_ok=True); files.remove(f); removed += 1
        total = sum(f.stat().st_size for f in files)
        while files and total > max_bytes:
            f = files.pop(0); total -= f.stat().st_size; f.unlink(missing_ok=True); removed += 1
    except OSError:
        pass
    return removed


def spill_dir(root: Path | str | None = None) -> Path:
    root = str(root) if root else os.environ.get("ANDROMEDA_WORKSPACE")
    if not root:
        from app.core.workspace import get_workspace_root
        root = str(get_workspace_root())
    return Path(root) / ".andromeda" / "tool-output"


def _check_spill_dir(d: Path, levels: int = 2) -> None:
    """V2-SEC-02: `.andromeda` o `tool-output` no pueden ser enlaces ni resolver fuera de la raíz (si no, escritura, chmod y purga
    saldrían del workspace). Lanza OSError: el llamador degrada a recorte sin disco. `levels` = carpetas propias bajo la raíz."""
    propias = [d, *d.parents][:levels]
    root = propias[-1].parent
    for c in propias:
        if c.is_symlink():
            raise OSError("directorio de salida es un enlace simbólico")
    if d.exists() and root.resolve() not in d.resolve().parents:
        raise OSError("directorio de salida fuera del workspace")


# E14: volcado por turno, `<ws>/.andromeda/scratch/<turno>/`. Mismos permisos, comprobación de enlaces y purga que `tool-output`.
def scratch_dir(turn: str, root: Path | str) -> Path:
    seguro = re.sub(r"[^A-Za-z0-9_-]", "_", str(turn or ""))[:64] or "turno"
    return Path(root) / ".andromeda" / "scratch" / seguro


def _open_scratch(turn: str, root: Path | str) -> Path:
    d = scratch_dir(turn, root)
    _check_spill_dir(d, 3)
    nuevo = not d.exists()
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    _check_spill_dir(d, 3)
    if nuevo:
        base = d.parent
        ignora = base / ".gitignore"                       # la carpeta no debe aparecer en el git del proyecto
        if not ignora.is_symlink() and not ignora.exists():
            ignora.write_text("*\n", encoding="utf-8")
        for otra in list(base.iterdir()):
            if otra != d and otra.is_dir() and not otra.is_symlink():
                purge(otra, pattern="*")
                try:
                    otra.rmdir()                           # solo si quedó vacía
                except OSError:
                    pass
    purge(d)
    return d


def write_scratch(name: str, text: str, turn: str, root: Path | str) -> str | None:
    """Escribe (o reemplaza) un archivo de trabajo del turno, sin secretos. Ruta relativa, o None sin disco."""
    if not re.fullmatch(r"[a-z_]{1,40}\.md", name):
        return None
    try:
        d = _open_scratch(turn, root)
        tmp = d / f".{name}.{uuid.uuid4().hex[:8]}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text if _raw_enabled() else redact_secrets(text)[0])
            os.replace(tmp, d / name)
        finally:
            tmp.unlink(missing_ok=True)
        return (d / name).relative_to(Path(root)).as_posix()
    except OSError:
        return None


# AND-13: el tope se expresa en TOKENS (estimador del proyecto) y se deriva de la ventana detectada; sin ventana, de la banda del modelo.
CTX_FRACTION = 0.04            # parte de num_ctx que una sola salida de herramienta puede ocupar (hipótesis, no medida)
MIN_TOKENS, MAX_TOKENS = 500, 8000
EXTERNAL_SUFFIX = ".ext.txt"
ID_RE = re.compile(r"^[A-Za-z0-9_]{1,40}-[0-9a-f]{8}$")
_RELEVANT_KEYS = ("error", "message", "status", "state", "code", "id", "name", "title", "count", "total", "url", "path", "result", "ok", "success")
_LOG_RE = re.compile(r"error|exception|traceback|fail|fatal|panic|warn|denied|timeout", re.I)


def est_tokens(text: str) -> int:
    """Estimador de tokens del proyecto (mcp/tool_budget); una ESTIMACIÓN, no el tokenizador real."""
    from app.mcp.tool_budget import est_tokens as _e
    return _e(text or "")


def limit_tokens_for(model: str, num_ctx: int | None = None) -> int:
    """Tope de tokens por salida: fracción de la ventana detectada (acotada); sin ventana, el equivalente de la banda del modelo."""
    if num_ctx and num_ctx > 0:
        return max(MIN_TOKENS, min(MAX_TOKENS, int(num_ctx * CTX_FRACTION)))
    return max(MIN_TOKENS, est_tokens("x" * limit_for(model)))


def relevant_fields(text: str, max_chars: int = 500) -> str:
    """AND-13: «campos relevantes» de una salida grande: JSON → escalares clave y forma; log/texto → líneas de error/aviso.
    Solo extrae del texto ya redactado. Nunca lanza."""
    try:
        t = (text or "").lstrip()
        if t[:1] in "{[":
            d = json.loads(t)
            if isinstance(d, list):
                forma = f"lista de {len(d)} elementos"
                if d and isinstance(d[0], dict):
                    forma += f"; claves del primero: {', '.join(list(d[0])[:8])}"
                return forma[:max_chars]
            if isinstance(d, dict):
                esc = [f"{k}={json.dumps(d[k], ensure_ascii=False)[:80]}" for k in _RELEVANT_KEYS
                       if k in d and not isinstance(d[k], (dict, list))]
                comp = [f"{k}[{len(v)}]" for k, v in d.items() if isinstance(v, (dict, list))][:6]
                return "; ".join(esc[:8] + ([f"estructuras: {', '.join(comp)}"] if comp else []))[:max_chars]
        malas = [ln.strip()[:160] for ln in t.splitlines() if _LOG_RE.search(ln)]
        if malas:
            return f"{len(malas)} líneas con error/aviso; primeras: " + " | ".join(malas[:3])[:max_chars]
    except (ValueError, TypeError):
        pass
    return ""


def store_artifact(text: str, tool: str = "resultado", root: Path | str | None = None, *, turn: str | None = None,
                   external: bool = False) -> tuple[str, str] | None:
    """AND-13: guarda `text` (SIN secretos) como artefacto persistente con id estable; (artifact_id, ruta_relativa) o None sin disco.
    Misma carpeta, permisos y purga (edad/tamaño) que el desbordamiento. E14: con `turn`, en la carpeta de ese turno; `external` marca
    en el nombre que el contenido viene de fuera, para que al releerlo siga siendo DATO."""
    try:
        if turn is not None and root:
            d = _open_scratch(turn, root)
        else:
            d = spill_dir(root)
            _check_spill_dir(d)
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
            _check_spill_dir(d)
            purge(d)
        body = text if _raw_enabled() else redact_secrets(text)[0]
        aid = f"{''.join(c if c.isalnum() else '_' for c in tool)[:40] or 'r'}-{uuid.uuid4().hex[:8]}"
        nombre = f"{aid}{EXTERNAL_SUFFIX if external else '.txt'}"
        fd = os.open(d / nombre, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        base = Path(root) if root else Path(os.environ.get("ANDROMEDA_WORKSPACE") or d.parents[1])
        return aid, (d / nombre).relative_to(base).as_posix()
    except OSError:
        return None


def find_artifact(aid: str, root: Path | str | None = None) -> tuple[str, bool] | None:
    """(texto, viene_de_fuera) de un artefacto por su id, esté en `tool-output` o en la carpeta de un turno. None si el id no es válido o
    no existe. Solo ids con la forma que genera `store_artifact`."""
    if not isinstance(aid, str) or not ID_RE.match(aid):
        return None
    try:
        d = spill_dir(root)
        turnos = d.parent / "scratch"
        carpetas = [(d, 2)]
        if turnos.is_dir() and not turnos.is_symlink():
            carpetas += [(t, 3) for t in turnos.iterdir() if t.is_dir()]
        for c, niveles in carpetas:
            for sufijo in (".txt", EXTERNAL_SUFFIX):
                f = c / f"{aid}{sufijo}"
                if f.is_file() and not f.is_symlink():
                    _check_spill_dir(c, niveles)
                    return f.read_text(encoding="utf-8", errors="replace"), sufijo == EXTERNAL_SUFFIX
    except OSError:
        pass
    return None


def read_artifact(aid: str, root: Path | str | None = None) -> str | None:
    """Texto de un artefacto por su id (None si no existe)."""
    got = find_artifact(aid, root)
    return got[0] if got else None


def maybe_spill(text: str, tool: str, limit_chars: int = LIMIT_BY_BAND["small"], *, limit_tokens: int | None = None) -> tuple[str, str | None]:
    """(texto_para_el_modelo, ruta_relativa|None). Si cabe, devuelve el texto tal cual. Con `limit_tokens` el criterio es en tokens
    estimados (AND-13); sin él, el histórico en caracteres."""
    excede = est_tokens(text) > limit_tokens if limit_tokens else len(text or "") > limit_chars
    if not excede:
        return text, None
    if limit_tokens:
        limit_chars = max(200, limit_tokens * 4)           # recorte de emergencia sin disco: misma proporción de la estimación
    try:
        d = spill_dir()
        _check_spill_dir(d)
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        _check_spill_dir(d)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        purge(d)
        hidden = 0
        body = text
        if not _raw_enabled():
            body, hidden = redact_secrets(text)
        name = f"{''.join(c if c.isalnum() else '_' for c in tool)[:40]}-{uuid.uuid4().hex[:8]}.txt"
        fd = os.open(d / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        root = Path(os.environ.get("ANDROMEDA_WORKSPACE") or d.parents[1])
        rel = (d / name).relative_to(root).as_posix()
    except OSError:
        return text[:limit_chars] + f"\n[… recortado: {len(text)} caracteres en total]", None     # sin disco: recorta, no falla
    head = "\n".join(body.splitlines()[:HEAD_LINES])[:HEAD_CHARS]
    campos = relevant_fields(body)
    aviso = f" {hidden} valor(es) sensible(s) ocultado(s) en el archivo; no los pidas." if hidden else ""
    lines = text.count("\n") + 1
    return (f"[Salida grande: {len(text)} caracteres, {lines} líneas. Guardada en «{rel}». Lee tramos con "
            f"read_file(path=\"{rel}\", offset=<línea inicial>, limit=<nº de líneas>).{aviso}]"
            + (f"\nCampos relevantes: {campos}" if campos else "") + f"\nPrimeras líneas:\n{head}"), rel


def limit_for(model: str) -> int:
    """Tope de caracteres por salida de herramienta según el tamaño del modelo (desconocido → el más conservador)."""
    from app.mcp.tool_budget import parse_params_b
    b = parse_params_b(model)
    band = "small" if not b or b <= 9.5 else "mid" if b <= 16.5 else "large"
    return LIMIT_BY_BAND[band]
