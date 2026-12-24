"""
diagnostics.py — Registro de diagnóstico: qué hace Andromeda por dentro.

Nace de un problema concreto: los tests pasaban, la aplicación fallaba al
usarla, y averiguar por qué costaba varios intentos a ciegas. Este registro
anota cada decisión del pipeline —si se buscó en internet y por qué, qué prompt
recibió el modelo, qué devolvió cada motor, cuánto tardó cada paso— para que un
fallo se diagnostique mirando, no conjeturando.

Se guarda en memoria y en un JSONL (permisos 0600, carpeta 0700) que se puede
borrar desde el panel.

PRIVACIDAD: por defecto NO se guarda el contenido del usuario (prompts,
respuestas, cuerpos de petición): solo longitudes, tiempos y modelos. Guardarlo
exige activar «con contenido» a propósito, no se persiste entre arranques y en
incógnito nunca se guarda.
"""
from __future__ import annotations

from app.platform_support import paths as _paths
import contextvars
import os
import sys
import threading
import time
from collections import deque
from typing import Any

# Tope de eventos. Suficiente para reconstruir una sesión de trabajo sin que el
# registro crezca sin control: al llegar al tope se descartan los más antiguos.
_MAX_EVENTS = 40000
_MAX_DETAIL = 60_000          # caracteres por evento (un prompt largo cabe entero)
_MAX_FILE = 100 * 1024 * 1024  # el archivo de registro rota al llegar aquí

_lock = threading.Lock()
_file_lock = threading.Lock()
_events: deque[dict] = deque()      # el tope lo aplica _push (por número y por bytes)
# Tope por MEMORIA además del tope por número: con 40 000 eventos y hasta 60 000 caracteres de detalle cada uno (contenido activado), el búfer podía
# llegar a cientos de MB. Se descartan los más antiguos al superar _MAX_BYTES (estimación; ANDROMEDA_DIAG_MAX_MB lo cambia, 0 = sin tope por bytes).
try:
    _MAX_BYTES = int(float(os.environ.get("ANDROMEDA_DIAG_MAX_MB", "2")) * 1024 * 1024)
except ValueError:
    _MAX_BYTES = 2 * 1024 * 1024
_sizes: deque[int] = deque()
_bytes = 0


def _estima(ev: dict) -> int:
    """Estimación barata del peso en memoria de un evento (texto + datos + estructura)."""
    d = ev.get("data") or {}
    return 400 + len(ev.get("detail") or "") + len(ev.get("event") or "") + (64 * len(d) + sum(len(str(v)) for v in d.values()) if d else 0)
# Conserva la consola de desarrollo al ejecutar desde fuentes.
_enabled = (os.environ.get("ANDROMEDA_DIAGNOSTICS", "").strip().lower() in {"1", "true", "on", "yes"}
            if getattr(sys, "frozen", False)
            else os.environ.get("ANDROMEDA_DIAGNOSTICS", "1").lower() not in ("0", "false", "off", "no"))
_seq = 0

# PRIVACIDAD (auditoría A1). Por defecto NO se guarda el contenido del usuario (prompts, respuestas, cuerpos de petición):
# solo longitudes y tiempos. Guardarlo exige activarlo a propósito (interruptor del panel o ANDROMEDA_DIAGNOSTICS_CONTENT=1),
# no se persiste entre arranques y en incógnito NUNCA se guarda, aunque esté activado.
_content = os.environ.get("ANDROMEDA_DIAGNOSTICS_CONTENT", "0").lower() in ("1", "true", "on", "yes")
# N-06 (decisión, docs/dev/adr-sec11-arranques.md): el registro de METADATOS sigue encendido de serie (sin él no se
# reconstruye un fallo y no lleva contenido); el registro CON contenido caduca solo. Activarlo desde el panel lo deja
# encendido _CONTENT_TTL_S (60 min por defecto, ANDROMEDA_DIAG_CONTENT_TTL_MIN) y después se apaga sin intervención.
# Quien lo activa por variable de entorno (desarrollo) no tiene caducidad. Los JSONL de más de _RETENTION_DAYS se borran.
_CONTENT_TTL_S = max(60.0, float(os.environ.get("ANDROMEDA_DIAG_CONTENT_TTL_MIN", "60") or 60) * 60)
_RETENTION_DAYS = 14
_content_until: float | None = None
_incognito: contextvars.ContextVar[bool] = contextvars.ContextVar("andromeda_diag_incognito", default=False)


def is_enabled() -> bool:
    return _enabled


def set_enabled(value: bool) -> None:
    """Activa o desactiva el registro. Al desactivar se vacía."""
    global _enabled
    _enabled = bool(value)
    if not _enabled:
        set_content_logging(False)          # apagar el registro apaga también «con contenido»
        clear()


def content_logging_enabled() -> bool:
    global _content, _content_until
    if _content and _content_until is not None and time.time() >= _content_until:
        _content, _content_until = False, None                  # N-06: caducó
    return _content


def accepts_private_detail() -> bool:
    """Evita construir cuerpos completos si la consola no los va a utilizar."""
    return _enabled and not _incognito.get() and content_logging_enabled()


def content_logging_until() -> float | None:
    """Hasta cuándo se guarda contenido (epoch), o None si está apagado o no caduca."""
    return _content_until if content_logging_enabled() else None


def set_content_logging(value: bool, *, ttl_s: float | None = None) -> None:
    """Activa/desactiva el guardado de contenido del usuario (apagado de serie, no se persiste). Al activarlo desde la
    interfaz caduca solo tras `ttl_s` (por defecto _CONTENT_TTL_S)."""
    global _content, _content_until
    _content = bool(value)
    _content_until = (time.time() + (ttl_s if ttl_s is not None else _CONTENT_TTL_S)) if _content else None


def purge_old_files(days: int | None = None, *, now: float | None = None) -> int:
    """N-06: borra los diagnostics*.jsonl sin tocar desde hace más de `days` días (14 por defecto). Devuelve cuántos."""
    limite = (now if now is not None else time.time()) - (days if days is not None else _RETENTION_DAYS) * 86400
    n = 0
    flush()
    with _file_lock:
        for f in _log_dir().glob("diagnostics*.jsonl"):
            try:
                if f.stat().st_mtime < limite:
                    f.unlink()
                    n += 1
            except OSError:
                pass
    return n


def set_incognito(value: bool) -> None:
    """Marca la tarea actual como incógnito: sus eventos no llevan contenido. Se hereda por las tareas que lance."""
    _incognito.set(bool(value))


def clear() -> None:
    global _bytes
    with _lock:
        _events.clear()
        _sizes.clear()
        _bytes = 0


def _scrub_data(v, depth: int = 0):
    """SA5-02: `data` (dict libre) llegaba a memoria, JSONL y exportación SIN depurar; `detail` sí pasaba por credentials.scrub."""
    from app.security.credentials import scrub
    if isinstance(v, str):
        return scrub(v)
    if depth > 4:
        return v
    if isinstance(v, dict):
        return {k: _scrub_data(x, depth + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_scrub_data(x, depth + 1) for x in v[:200]]
    return v


def _push(ev: dict) -> None:
    """Añade el evento y descarta los más antiguos por número y por bytes. Llamar con `_lock` tomado."""
    global _bytes
    n = _estima(ev)
    _events.append(ev)
    _sizes.append(n)
    _bytes += n
    while _events and (len(_events) > _MAX_EVENTS or (_MAX_BYTES > 0 and _bytes > _MAX_BYTES and len(_events) > 1)):
        _events.popleft()
        _bytes -= _sizes.popleft()


def log(
    category: str,
    event: str,
    *,
    detail: str = "",
    data: dict[str, Any] | None = None,
    level: str = "info",
    duration_ms: float | None = None,
    private: bool = False,
) -> None:
    """Anota un evento.

    Args:
        category: qué subsistema lo produce (chat, search, mcp, memory, ollama…)
        event:    qué ha pasado, en una línea
        detail:   texto largo (un prompt, una respuesta, un error)
        data:     datos estructurados para inspeccionar
        level:    info | warn | error | success
        duration_ms: cuánto tardó, si aplica
        private:  `detail` contiene texto del usuario o del modelo. Solo se guarda si se activó el
                  contenido y la tarea NO es incógnito; si no, queda la longitud.
    """
    if not _enabled:
        return
    global _seq
    from app.security.credentials import scrub                 # P71: ningún valor de credencial resuelto llega al registro
    detail = scrub(str(detail or ""))
    if data:
        data = _scrub_data(data)
    if private and (_incognito.get() or not content_logging_enabled()):
        detail = f"[contenido no registrado · {len(detail)} caracteres]" if detail else ""
    if len(detail) > _MAX_DETAIL:
        detail = detail[:_MAX_DETAIL] + f"\n… [recortado: {len(detail) - _MAX_DETAIL} caracteres más]"
    with _lock:
        _seq += 1
        ev = {
            "seq": _seq,
            "ts": time.time(),
            "category": category,
            "event": event,
            "detail": detail,
            "data": data or {},
            "level": level,
            "duration_ms": round(duration_ms, 1) if duration_ms is not None else None,
        }
        _push(ev)
    _to_file(ev)


def _log_dir():
    from pathlib import Path
    return _paths.data_dir() / "logs"


def _private_dir(d) -> None:
    try:
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(d, 0o700)
    except OSError:
        pass


def _private_file(f) -> None:
    try:
        os.chmod(f, 0o600)
    except OSError:
        pass


def delete_files() -> int:
    """Borra del disco todos los diagnostics*.jsonl. Devuelve cuántos."""
    n = 0
    d = _log_dir()
    flush()                                   # lo pendiente se escribe y se borra con el resto: no quedan restos
    with _file_lock:
        for f in d.glob("diagnostics*.jsonl"):
            try:
                f.unlink()
                n += 1
            except OSError:
                pass
    return n


# PERF-2 (a): un único escritor con búfer. Antes cada evento abría, comprobaba y cerraba el JSONL (≈13 aperturas y 26 chmod
# por mensaje). Ahora los eventos se acumulan y se escriben de una vez: al final de cada turno (flush() desde el chat), cada
# _FLUSH_LINES líneas, como mucho _FLUSH_S segundos después del primer evento pendiente (temporizador) y al cerrar
# (atexit y apagado de la app). Cada línea recuerda su carpeta de destino: cambiar de carpeta de datos no la desvía.
_FLUSH_LINES = 64
_FLUSH_S = 1.0
_buf_lock = threading.Lock()
_buffer: list[tuple[str, str]] = []          # (carpeta de logs, línea JSON)
_buf_since = 0.0
_timer: threading.Timer | None = None
_dir_ok: set[str] = set()                    # carpetas ya creadas con 0700 (no se repite mkdir+chmod en cada vaciado)


def _to_file(ev: dict) -> None:
    """Además de la memoria, cada evento va a un archivo JSONL: si la app se cierra o falla, el registro sigue ahí para el
    informe. Se encola; flush() lo escribe (ver PERF-2 arriba)."""
    import json
    from pathlib import Path
    global _buf_since, _timer
    try:
        linea = json.dumps(ev, ensure_ascii=False, default=str) + "\n"
        destino = str(_log_dir())
        if destino not in _dir_ok:            # la carpeta (0700) existe desde el primer evento, como antes; una vez por carpeta
            _private_dir(Path(destino))
            _dir_ok.add(destino)
    except Exception:                         # noqa: BLE001 — el registro nunca debe romper la aplicación
        return
    vaciar = False
    with _buf_lock:
        if not _buffer:
            _buf_since = time.monotonic()
        _buffer.append((destino, linea))
        if len(_buffer) >= _FLUSH_LINES or time.monotonic() - _buf_since >= _FLUSH_S:
            vaciar = True
        elif _timer is None:
            _timer = threading.Timer(_FLUSH_S, _flush_por_tiempo)
            _timer.daemon = True
            _timer.start()
    if vaciar:
        flush()


def _flush_por_tiempo() -> None:
    global _timer
    with _buf_lock:
        _timer = None
    flush()


def flush() -> int:
    """Escribe en disco los eventos pendientes. Devuelve cuántas líneas escribió. Seguro de llamar desde cualquier hilo."""
    from pathlib import Path
    global _timer
    # Se coge el lote DENTRO del cerrojo del archivo: si dos hilos vacían a la vez, antes el segundo lote podía escribirse antes
    # que el primero y el registro quedaba desordenado (orden de cerrojos: _file_lock → _buf_lock; nadie los toma al revés).
    with _file_lock:
        with _buf_lock:
            pendientes = list(_buffer)
            _buffer.clear()
            if _timer is not None:
                _timer.cancel()
                _timer = None
        if not pendientes:
            return 0
        return _write_batch(pendientes)


def _write_batch(pendientes: list[tuple[str, str]]) -> int:
    from pathlib import Path
    grupos: dict[str, list[str]] = {}
    for destino, linea in pendientes:
        grupos.setdefault(destino, []).append(linea)
    escritas = 0
    # (ya dentro de _file_lock: lo toma flush)
    for destino, lineas in grupos.items():
        try:
            d = Path(destino)
            if destino not in _dir_ok or not d.is_dir():
                _private_dir(d)
                _dir_ok.add(destino)
            f = d / "diagnostics.jsonl"
            try:
                if f.stat().st_size > _MAX_FILE:
                    os.replace(f, d / "diagnostics.1.jsonl")
                    _private_file(d / "diagnostics.1.jsonl")
            except FileNotFoundError:
                pass
            fd = os.open(f, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write("".join(lineas))
                st = os.fstat(fh.fileno())
            if st.st_mode & 0o077:
                _private_file(f)
            escritas += len(lineas)
        except OSError:
            pass                          # el registro nunca debe romper la aplicación
    return escritas


import atexit as _atexit  # noqa: E402

_atexit.register(flush)


def file_path() -> str:
    flush()                                   # quien pide la ruta va a leer el archivo: que esté completo
    return str(_log_dir() / "diagnostics.jsonl")


def get_events(since_seq: int = 0, category: str = "", level: str = "") -> list[dict]:
    """Eventos posteriores a `since_seq`, opcionalmente filtrados."""
    with _lock:
        # Los sondeos de la consola suelen pedir solo los últimos eventos.
        if _events and since_seq >= _events[-1]["seq"]:
            return []
        if not _events or since_seq < _events[0]["seq"]:
            salida = list(_events)
        else:
            salida = []
            for item in reversed(_events):
                if item["seq"] <= since_seq:
                    break
                salida.append(item)
            salida.reverse()
    if category:
        salida = [e for e in salida if e["category"] == category]
    if level:
        salida = [e for e in salida if e["level"] == level]
    return salida


def stats() -> dict:
    with _lock:
        total = len(_events)
        por_categoria: dict[str, int] = {}
        por_nivel: dict[str, int] = {}
        for e in _events:
            por_categoria[e["category"]] = por_categoria.get(e["category"], 0) + 1
            por_nivel[e["level"]] = por_nivel.get(e["level"], 0) + 1
        ultimo = _events[-1]["seq"] if _events else 0
    return {
        "enabled": _enabled,
        "total": total,
        "capacity": _MAX_EVENTS,
        "approx_bytes": _bytes,
        "max_bytes": _MAX_BYTES,
        "last_seq": ultimo,
        "by_category": por_categoria,
        "by_level": por_nivel,
    }


def as_text() -> str:
    """Registro completo en texto plano, para copiar o guardar en un archivo."""
    from datetime import datetime

    lineas = [
        "=" * 78,
        "ANDROMEDA — REGISTRO DE DIAGNÓSTICO",
        f"Generado: {datetime.now().isoformat(timespec='seconds')}",
        "",
        "Contiene los prompts y respuestas completos de esta sesión.",
        "Revísalo antes de compartirlo si hay algo personal.",
        "=" * 78,
        "",
    ]
    with _lock:
        eventos = list(_events)
    if not eventos:
        lineas.append("(sin eventos: ¿está activado el registro?)")
        return "\n".join(lineas)

    t0 = eventos[0]["ts"]
    for e in eventos:
        rel = e["ts"] - t0
        dur = f" [{e['duration_ms']}ms]" if e["duration_ms"] is not None else ""
        lineas.append(
            f"[{rel:8.3f}s] {e['level'].upper():7} {e['category']:10} "
            f"{e['event']}{dur}"
        )
        if e["data"]:
            for k, v in e["data"].items():
                lineas.append(f"{'':22}{k}: {v}")
        if e["detail"]:
            for linea in str(e["detail"]).split("\n"):
                lineas.append(f"{'':22}| {linea}")
        lineas.append("")
    return "\n".join(lineas)


class timed:
    """Mide un bloque y lo anota al salir.

    Uso:
        with timed("search", "búsqueda web") as t:
            resultados = await buscar()
            t.data["resultados"] = len(resultados)
    """

    def __init__(self, category: str, event: str, **kw):
        self.category, self.event, self.kw = category, event, kw
        self.data: dict[str, Any] = {}
        self.detail = ""
        self.level = "info"
        self._t0 = 0.0

    def __enter__(self):
        self._t0 = time.perf_counter()
        return self

    def __exit__(self, exc_type, exc, tb):
        ms = (time.perf_counter() - self._t0) * 1000
        if exc is not None:
            self.level = "error"
            self.detail = f"{exc_type.__name__}: {exc}"
        log(self.category, self.event, detail=self.detail, data=self.data,
            level=self.level, duration_ms=ms, **self.kw)
        return False        # nunca silencia la excepción
