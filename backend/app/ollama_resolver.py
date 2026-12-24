"""
ollama_resolver.py — Detecta automáticamente la URL de Ollama que funciona.

Problema: en Docker Desktop (Windows/Mac), Ollama corre en el HOST y el backend
puede llegar por varias rutas. En la app de escritorio corre nativo en localhost.
Este módulo prueba varias hasta encontrar una.

IMPORTANTE (bug Windows): la detección usa la librería ESTÁNDAR (urllib), no
httpx. Motivo: en el .exe empaquetado con PyInstaller, si falta cualquier
dependencia oculta de httpx (httpcore/h11/certifi), toda llamada httpx falla en
silencio y Ollama parece "no detectado" aunque esté corriendo. urllib siempre se
empaqueta (es stdlib), así que la detección es fiable en el binario.
"""
import asyncio
import json
import logging
import urllib.request

logger = logging.getLogger("andromeda.ollama")

# URLs candidatas en orden de preferencia.
# En Windows 'localhost' puede resolver IPv6 (::1) mientras Ollama escucha en
# IPv4 → 127.0.0.1 primero para garantizar IPv4.
CANDIDATE_URLS = [
    "http://127.0.0.1:11434",              # app nativa Windows/Mac (IPv4 explícito)
    "http://localhost:11434",              # app nativa (alias)
    "http://host.docker.internal:11434",   # Docker Desktop Windows/Mac
    "http://172.17.0.1:11434",             # Docker bridge gateway (Linux)
    "http://gateway.docker.internal:11434",# algunas versiones de Docker
]

OLLAMA_PORT = 11434


def is_ollama_url(url: str | None) -> bool:
    """¿Esta URL apunta al puerto de Ollama? (para no repetir el número en otros módulos)."""
    return f":{OLLAMA_PORT}" in (url or "")


def ollama_url(settings=None) -> str:
    """LA URL de Ollama (B5): la configurada en `settings.ollama_base_url`; si no, la última que respondió; si no, el primer candidato.

    Es el único sitio que conoce un valor por defecto: el resto de la app llama a esta función en vez de repetir la URL.
    """
    configurada = (getattr(settings, "ollama_base_url", "") or "").strip().rstrip("/")
    return configurada or _resolved_url or CANDIDATE_URLS[0]


_resolved_url: str | None = None
# Opener que IGNORA proxies del sistema (clave en Windows con VPN/proxy: si no,
# las peticiones a localhost se enrutan por el proxy y fallan).
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def probe_sync(url: str, timeout: float = 2.5) -> dict | None:
    """Comprueba /api/tags con urllib (stdlib). Devuelve el JSON o None.

    Síncrono a propósito: lo llamamos vía asyncio.to_thread para no bloquear el
    event loop. Bulletproof en el .exe (no depende de httpx).
    """
    try:
        req = urllib.request.Request(
            f"{url}/api/tags",
            headers={"User-Agent": "andromeda", "Accept": "application/json"},
        )
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) == 200:
                return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    return None


def _default_timeout() -> float:
    """Timeout al sondear Ollama.

    En los tests no hay Ollama, así que cada sondeo agota su tiempo completo y
    el arranque de la aplicación tardaba ~2,6 s. Con 300 tests que crean la app,
    eso son minutos de espera pura. En producción se mantiene el margen amplio
    porque Ollama puede tardar en responder si está cargando un modelo.
    """
    import os
    if os.environ.get("ANDROMEDA_ENVIRONMENT") == "test":
        return 0.25
    return 2.5


async def _probe(url: str, timeout: float | None = None) -> dict | None:
    return await asyncio.to_thread(probe_sync, url, timeout or _default_timeout())


# Cuándo se comprobó por última vez sin éxito. Sin esto, cada llamada reprueba
# TODAS las URLs candidatas: con Ollama apagado eso son ~260 ms por petición, y
# la interfaz consulta el estado cada 3 segundos.
_last_failure: float = 0.0
_FAILURE_CACHE_S = 5.0
# PERF: lo mismo con el ÉXITO. El chat llamaba a resolve_ollama_url dos veces por mensaje (y la interfaz cada 3 s) y cada
# llamada era un GET /api/tags completo, que en Ollama recorre los manifiestos de todos los modelos instalados. Si la URL
# respondió hace menos de esto, se da por buena. Si Ollama cae justo en ese intervalo, la petición siguiente falla con el
# error de conexión normal (ya tratado) y la caché se olvida con reset_cache()/el fallo siguiente.
_last_success: float = 0.0
_SUCCESS_CACHE_S = 3.0


async def resolve_ollama_url(preferred: str | None = None) -> str | None:
    """Devuelve la primera URL de Ollama que responde a /api/tags.

    Si la última búsqueda falló hace poco, se devuelve None sin volver a
    sondear: Ollama no aparece de un segundo a otro, y reprobar en cada
    petición hace que toda la interfaz vaya lenta cuando está apagado.
    """
    global _resolved_url, _last_failure, _last_success

    import time as _t
    # Si la última búsqueda falló hace menos de _FAILURE_CACHE_S, no se vuelve a
    # sondear: Ollama no aparece de un segundo a otro, y reprobar todas las URLs
    # en cada petición hace que la interfaz vaya lenta cuando está apagado.
    # `reset_cache()` la invalida cuando el usuario cambia la configuración.
    if not _resolved_url and (_t.monotonic() - _last_failure) < _FAILURE_CACHE_S:
        return None
    if (_resolved_url and (not preferred or preferred.rstrip("/") == _resolved_url.rstrip("/"))
            and (_t.monotonic() - _last_success) < _SUCCESS_CACHE_S):
        return _resolved_url

    urls = []
    if _resolved_url:
        urls.append(_resolved_url)
    if preferred and preferred not in urls:
        urls.append(preferred)
    urls += [u for u in CANDIDATE_URLS if u not in urls]

    for url in urls:
        if await _probe(url) is not None:
            if _resolved_url != url:
                logger.info(f"Ollama encontrado en: {url}")
            _resolved_url = url
            _last_success = _t.monotonic()
            return url

    _resolved_url = None
    _last_success = 0.0
    _last_failure = _t.monotonic()
    logger.warning("Ollama no encontrado en ninguna URL candidata")
    return None


async def resolve_with_models(preferred: str | None = None) -> tuple[str | None, list[str]]:
    """Como resolve_ollama_url pero además devuelve la lista de modelos instalados,
    en una sola pasada (evita una segunda petición)."""
    global _resolved_url
    urls = []
    if _resolved_url:
        urls.append(_resolved_url)
    if preferred and preferred not in urls:
        urls.append(preferred)
    urls += [u for u in CANDIDATE_URLS if u not in urls]

    for url in urls:
        data = await _probe(url)
        if data is not None:
            _resolved_url = url
            models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
            return url, models
    _resolved_url = None
    return None, []


ESPERA_MAX_S = 60.0          # cuánto se espera a que Ollama esté listo al arrancar
ESPERA_PRIMERA_S = 1.0       # primera espera entre intentos
ESPERA_FACTOR = 1.6          # cada espera es esta vez mayor que la anterior
ESPERA_TOPE_S = 8.0          # ninguna espera pasa de esto
_waiting = False


def is_waiting() -> bool:
    """True mientras Andromeda espera a que Ollama responda tras arrancar (los fallos de red son esperados)."""
    return _waiting


async def wait_for_ollama(preferred: str | None = None, *, max_s: float = ESPERA_MAX_S,
                          sleep=None) -> tuple[str | None, list[str]]:
    """Reintenta con espera creciente hasta `max_s`. Devuelve (url, modelos) o (None, []).

    No arranca Ollama nunca: solo espera a que el usuario, el sistema o desktop.py (ajuste «Arrancar Ollama», SEC-11) lo arranque.
    Silencioso: no escribe warnings ni errores mientras espera.
    """
    global _waiting
    import asyncio as _aio
    sleep = sleep or _aio.sleep
    _waiting = True
    try:
        espera, esperado = ESPERA_PRIMERA_S, 0.0
        while True:
            url, models = await resolve_with_models(preferred)
            if url:
                return url, models
            if esperado + espera > max_s:
                return None, []
            await sleep(espera)
            esperado += espera
            espera = min(espera * ESPERA_FACTOR, ESPERA_TOPE_S)
    finally:
        _waiting = False


def get_cached_url() -> str | None:
    return _resolved_url


def reset_cache() -> None:
    """Olvida la URL resuelta y el último fallo.

    Necesario cuando cambia la configuración de Ollama o entre pruebas: sin
    esto, un fallo cacheado hace que no se detecte un servidor que sí está.
    """
    global _resolved_url, _last_failure, _last_success
    _resolved_url = None
    _last_failure = 0.0
    _last_success = 0.0
