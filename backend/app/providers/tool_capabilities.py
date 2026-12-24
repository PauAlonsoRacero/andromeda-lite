"""model_capabilities() — una sola función basada en /api/show de Ollama, con caché (§4.2, F18)."""
from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace

_TTL = 600.0
_CACHE: dict[tuple[str, str], tuple[float, "ModelCaps"]] = {}


@dataclass(frozen=True)
class ModelCaps:
    tools: bool = False
    thinking: bool = False
    vision: bool = False
    raw: tuple = ()
    max_ctx: int | None = None          # Q1: contexto máximo que declara el modelo (model_info.*.context_length)
    degraded: tuple = ()                # capacidades declaradas que una sonda, una observación o una medición desmienten: ((nombre, motivo), …)

    @property
    def chat_capable(self) -> bool:
        """F50: Ollama ≥ 0.35.1 — los modelos «decision» anuncian sólo `decision`, no completion/tools/thinking; los de embeddings,
        sólo `embedding`. Sin capacidades (Ollama antiguo o /api/show vacío) no se descarta nada."""
        if not self.raw:
            return True
        return bool(set(self.raw) & {"completion", "chat", "tools", "thinking", "vision", "insert"})

    @property
    def tool_mode(self) -> str:
        """native si declara «tools»; si no, structured (el modelo sabe seguir un esquema JSON)."""
        return "native" if self.tools else "structured"


def parse_show(data: dict | None) -> ModelCaps:
    caps = tuple(str(c).lower() for c in ((data or {}).get("capabilities") or []))
    info = (data or {}).get("model_info") or {}
    mx = next((int(v) for k, v in info.items() if str(k).endswith(".context_length") and isinstance(v, (int, float)) and v > 0), None)
    return ModelCaps(tools="tools" in caps, thinking="thinking" in caps, vision="vision" in caps, raw=caps, max_ctx=mx)


BACKEND_ID = "ollama"                    # clave de `backend_caps` para el runtime nativo de Ollama


def effective_caps(caps: ModelCaps, model: str, backend_id: str = BACKEND_ID) -> ModelCaps:
    """Capacidades EFECTIVAS = lo que declara /api/show, degradado por lo que se ha comprobado (pruebas reales 08/12/2026:
    gemma4:12b declara «vision» y la medición dice que no; phi3.5 no admite herramientas y Ollama contesta 400). Orden: observación
    en uso real / sonda de `backend_caps` (la más reciente) y medición de visión (`vision_profile`). Solo se degrada, nunca se sube;
    lee tablas en caché (sin lanzar sondas ni red) y nunca lanza. Se aplica al LEER, no al guardar en caché: una observación nueva
    surte efecto sin esperar al TTL."""
    try:
        from app.providers import backend_caps
        deg: list[tuple[str, str]] = []
        kw: dict = {}
        for name, attr in (("tools", "tools"), ("thinking", "thinking")):
            if getattr(caps, attr):
                ok, why = backend_caps.effective(True, backend_id, model, name)
                if not ok:
                    kw[attr] = False
                    deg.append((name, why or ""))
        if caps.vision:
            ok, why = backend_caps.effective(True, backend_id, model, "vision")
            if ok:
                try:
                    from app.providers.vision_profile import failed_here
                    if failed_here(model):
                        ok, why = False, "declarada por el servidor pero la medición de visión de este equipo falló"
                except Exception:                        # noqa: BLE001 — sin almacén de visión no hay medición
                    pass
            if not ok:
                kw["vision"] = False
                deg.append(("vision", why or ""))
        return replace(caps, degraded=tuple(deg), **kw) if deg else caps
    except Exception:                                    # noqa: BLE001 — la capa de verificación nunca rompe la lectura
        return caps


def record_tools_unsupported(model: str, detail: str = "", backend_id: str = BACKEND_ID) -> None:
    """El runtime rechazó las herramientas nativas de este modelo (HTTP 400 «does not support tools»): se recuerda para que las
    tareas siguientes arranquen ya en modo estructurado, sin repetir la petición fallida. Invalida la caché de /api/show."""
    try:
        from app.providers import backend_caps
        backend_caps.observe(backend_id, model, "tools", False, detail or "does not support tools")
    except Exception:                                    # noqa: BLE001
        pass


async def model_capabilities(base_url: str, model: str,
                             fetch: Callable[[str, str], Awaitable[dict]] | None = None) -> ModelCaps:
    key = (base_url, model)
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _TTL:
        return effective_caps(hit[1], model)
    caps = await _fetch_caps(base_url, model, fetch)
    return effective_caps(caps, model) if caps.raw else caps


async def _fetch_caps(base_url: str, model: str,
                      fetch: Callable[[str, str], Awaitable[dict]] | None = None) -> ModelCaps:
    key = (base_url, model)
    if fetch is None:
        import httpx

        async def fetch(url: str, name: str) -> dict:
            async with httpx.AsyncClient(timeout=15, trust_env=False) as c:
                r = await c.post(f"{url.rstrip('/')}/api/show", json={"model": name})
                r.raise_for_status()
                return r.json()
    try:
        caps = parse_show(await fetch(base_url, model))
    except Exception:                                    # noqa: BLE001 — sin información: modo estructurado
        return ModelCaps()
    _CACHE[key] = (time.time(), caps)
    if caps.raw:                                         # Q3: «pensar» sale de la capacidad declarada, no solo del nombre
        from app.providers.reasoning import register_thinking
        register_thinking(model, caps.thinking)
    return caps


def clear_cache() -> None:
    _CACHE.clear()


async def filter_chat_models(base_url: str, names: list[str], fetch=None, *, timeout: float = 6.0) -> list[str]:
    """Deja sólo los modelos que pueden conversar (F50). Si /api/show falla para uno, se conserva (no se esconde por un error)."""
    import asyncio

    async def one(n: str) -> bool:
        try:
            caps = await asyncio.wait_for(model_capabilities(base_url, n, fetch), timeout=timeout)
        except Exception:                                # noqa: BLE001
            return True
        return caps.chat_capable
    if not names:
        return []
    ok = await asyncio.gather(*(one(n) for n in names))
    return [n for n, k in zip(names, ok, strict=True) if k]
