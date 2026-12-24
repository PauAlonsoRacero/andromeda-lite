"""core/decide_adapter.py — adaptador real de `core/decide.py` (DC-02) sobre el backend por defecto (Ollama nativo).

`generate(prompt, max_tokens=1, top_logprobs=N, seed, temperature=0)` hace UNA generación de UN token con `top_logprobs` vía
`backend_iface.OllamaAdapter.complete` y devuelve {"top_logprobs": [{token, logprob}]}; `structured` es el fallback con salida
estructurada (enum de etiquetas). La capacidad de logprobs la decide `backend_caps.logprobs_supported(backend_id, model)` (sondas):
sin ella `decide()` no pide logprobs, marca «sin calibrar» y usa `structured`.
Sigue detrás de ANDROMEDA_AD4_DECIDE (apagado por defecto): `decidir()` lanza DecideDeshabilitado si no está activo.
"""
from __future__ import annotations

import json
import re

from app.providers import backend_caps
from app.core import decide as D
from app.providers.backend_iface import OllamaAdapter


class DecideDeshabilitado(RuntimeError):
    """ANDROMEDA_AD4_DECIDE no está activo."""


def _base_url(base_url: str | None) -> str:
    if base_url:
        return base_url
    from app.providers import backend_profiles
    return backend_profiles.ollama_default().base_url


_EXTRA_MARCADOR = 6
_MARCADOR = re.compile(r"^\s*(<[^<>]*>|\|?[^\w\s]*channel[^\w]*)?\s*$", re.I)


def _es_marcador(entry) -> bool:
    """True si el token elegido del paso es vacío o un marcador especial (<...>, canal de razonamiento): no es una etiqueta."""
    if not entry:
        return False
    tok = entry.get("token") if isinstance(entry, dict) else None
    return isinstance(tok, str) and bool(_MARCADOR.match(tok))


class OllamaDecider:
    def __init__(self, model: str, *, base_url: str | None = None, backend_id: str = "ollama", timeout: float = 60.0):
        self.model, self.backend_id = model, backend_id
        self.adapter = OllamaAdapter(_base_url(base_url), backend_id=backend_id, timeout=timeout)

    def caps(self, backend_id: str, model: str) -> bool:
        return backend_caps.logprobs_supported(backend_id, model)

    async def generate(self, prompt: str, *, max_tokens: int = 1, top_logprobs: int = D.TOP_LOGPROBS, seed: int = 0, temperature: float = 0, **_) -> dict:
        msgs = [{"role": "user", "content": prompt}]
        c = await self.adapter.complete(msgs, self.model, logprobs_top=top_logprobs, max_tokens=max_tokens)
        first = (c.logprobs or [None])[0]
        # Modelos con canal de razonamiento (p. ej. gemma4) emiten primero un marcador especial («</channel>»): el primer token no es la
        # etiqueta. Se reintenta una vez con unos tokens más y se toma el primer token que no sea un marcador (los logprobs siguen siendo crudos).
        if _es_marcador(first):
            c2 = await self.adapter.complete(msgs, self.model, logprobs_top=top_logprobs, max_tokens=max_tokens + _EXTRA_MARCADOR)
            first = next((e for e in (c2.logprobs or []) if not _es_marcador(e)), first)
        return {"top_logprobs": list((first or {}).get("top") or [])}

    async def structured(self, prompt: str, labels: list[str], *, seed: int = 0, **_) -> str:
        schema = {"type": "object", "properties": {"etiqueta": {"type": "string", "enum": list(labels)}}, "required": ["etiqueta"]}
        c = await self.adapter.complete([{"role": "user", "content": prompt}], self.model, schema=schema, max_tokens=64)
        try:
            v = json.loads(c.content)
            return str(v.get("etiqueta") or "") if isinstance(v, dict) else ""
        except ValueError:
            return ""

    async def decidir(self, estado: str, pregunta: str, opciones: list[str], riesgo: str = "medio", **kw) -> dict:
        if not D.enabled():
            raise DecideDeshabilitado("ANDROMEDA_AD4_DECIDE no está activo")
        kw.setdefault("backend_id", self.backend_id)
        kw.setdefault("model", self.model)
        return await D.decide(estado, pregunta, opciones, riesgo, generate=self.generate, structured=self.structured, caps=self.caps, **kw)


def make_decider(model: str, *, base_url: str | None = None, **kw) -> OllamaDecider:
    return OllamaDecider(model, base_url=base_url, **kw)
