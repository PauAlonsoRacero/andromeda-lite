"""providers/gate.py — frontera de privacidad de los proveedores REMOTOS (NEW-29).

`ProviderRegistry.add` envuelve en `GatedProvider` todo proveedor con `local = False` (ya exigía `confirmed_remote`), así
que todo lo que sale a la nube (chat, stream, embeddings) pasa por aquí: mensajes, argumentos de llamadas a herramientas y
resultados de herramientas. Por cada llamada:

1. Política de red: `netpolicy.guard` (modo «Sin red», lista de salida) y anotación en el panel de red, sin contenido.
2. Clasificación S1/S2/S3 por mensaje, más una pasada sobre los mensajes unidos (datos partidos entre trozos).
   Lo ambiguo se pregunta al juez LOCAL (si no hay juez o falla, se trata como privado).
3. S1 sale igual; S2 sale desensibilizado de forma REVERSIBLE (NEW-30, `pseudonym.py`: marcadores estables y mapa local
   cifrado por conversación; la respuesta y los argumentos de herramientas se restauran en local); S3 se cambia por un marcador. Si el último mensaje es privado, la llamada se
   rechaza con `SensitivityBlocked` (error_key `err.sensitive_local_only`). No se reintenta con otro proveedor.
4. Se registra la decisión (nivel, tipos, acción) sin el contenido.
"""
from __future__ import annotations

import json
import os
from typing import AsyncIterator, Awaitable, Callable

from . import pseudonym
from . import sensitivity as sens
from .base import Capabilities, ChatResult, ModelProvider, ProviderError

Judge = Callable[[str], Awaitable[int]]
_DEFAULT = object()


class SensitivityBlocked(ProviderError):
    error_key = "err.sensitive_local_only"

    def __init__(self, kinds: dict | None = None):
        super().__init__("Contenido privado: solo se procesa en este equipo, no se ha enviado al proveedor remoto.")
        self.kinds = dict(kinds or {})


class RemoteOffline(ProviderError):
    error_key = "err.offline_mode"


async def local_judge(text: str) -> int:
    """Juez LOCAL para lo ambiguo: el modelo de `ANDROMEDA_PRIVACY_JUDGE_MODEL` en el Ollama local (nunca un remoto).
    Sin modelo configurado o ante cualquier fallo devuelve 3 (privado): la duda no se resuelve enviando."""
    model = os.environ.get("ANDROMEDA_PRIVACY_JUDGE_MODEL", "").strip()
    if not model:
        return 3
    try:
        from .registry import registry
        p = registry().get("ollama")
        if not p.local:
            return 3
        r = await p.chat(model, [
            {"role": "system", "content": "Clasifica la sensibilidad del texto del usuario. Responde SOLO S1 (se puede "
                                          "compartir), S2 (contiene datos personales) o S3 (privado: no debe salir del equipo)."},
            {"role": "user", "content": (text or "")[:4000]}], options={"temperature": 0, "num_predict": 6})
        t = (r.content or "").upper()
        for lvl in (3, 2, 1):
            if f"S{lvl}" in t:
                return lvl
    except Exception:                                    # noqa: BLE001 — juez caído = privado
        return 3
    return 3


def _args_text(args) -> str:
    if isinstance(args, dict):
        return "\n".join(f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}" for k, v in args.items())
    return args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)


class GatedProvider(ModelProvider):
    """Envuelve un proveedor remoto: nada sale sin pasar por el clasificador."""

    def __init__(self, inner: ModelProvider, *, judge: Judge | None | object = _DEFAULT):
        self.inner = inner
        self.id, self.kind, self.local = inner.id, inner.kind, False
        self.base_url = getattr(inner, "base_url", "")
        self.judge: Judge | None = local_judge if judge is _DEFAULT else judge          # type: ignore[assignment]

    def __getattr__(self, name):                         # api_key_name, _transport… del proveedor envuelto
        if name == "inner":
            raise AttributeError(name)
        return getattr(self.inner, name)

    # ── piezas ─────────────────────────────────────────────────────────────────────────────────────────────────────
    def _net(self, op: str, detail: str = "") -> None:
        from app.security.netpolicy import OfflineError, policy
        try:
            policy.guard("proveedor remoto", self.base_url or self.id, detail=f"{self.id} {op} {detail}".strip())
        except OfflineError as exc:
            e = RemoteOffline(str(exc))
            raise e from exc

    async def _level(self, text: str) -> tuple[int, dict, bool]:
        v = sens.classify(text)
        lvl, used = v.level, False
        if v.ambiguous:
            used = True
            try:
                j = await self.judge(text) if self.judge else 3
                lvl = max(lvl, int(j) if int(j) in (1, 2, 3) else 3)
            except Exception:                            # noqa: BLE001
                lvl = 3
            if lvl == 3 and v.level < 3:
                v.kinds["ambiguo"] = v.kinds.get("ambiguo", 0) + 1
        return lvl, v.kinds, used

    @staticmethod
    def desensitize(text: str, pmap: pseudonym.PseudonymMap) -> str:
        """S2 → marcadores estables reversibles (NEW-30). El mapa no sale de este equipo."""
        return pmap.pseudonymize(text)

    async def _prepare(self, messages: list[dict], op: str, pmap: pseudonym.PseudonymMap) -> list[dict]:
        msgs = [dict(m) for m in (messages or [])]
        piezas: list[tuple[int, str, object]] = []        # (índice de mensaje, campo, extra)
        textos: list[str] = []
        for i, m in enumerate(msgs):
            c = m.get("content")
            if isinstance(c, str):
                piezas.append((i, "content", None))
                textos.append(c)
            elif isinstance(c, list):                     # partes estilo OpenAI
                for j, part in enumerate(c):
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        piezas.append((i, "part", j))
                        textos.append(part["text"])
            for j, tc in enumerate(m.get("tool_calls") or []):
                fn = (tc or {}).get("function") or {}
                piezas.append((i, "tool", j))
                textos.append(_args_text(fn.get("arguments")))
        niveles: dict[int, int] = {}
        kinds: dict[str, int] = {}
        juez = False
        for (i, _campo, _x), t in zip(piezas, textos, strict=True):
            lvl, k, used = await self._level(t)
            juez = juez or used
            niveles[i] = max(niveles.get(i, 1), lvl)
            for a, n in k.items():
                kinds[a] = kinds.get(a, 0) + n
        for p in sens.cross_fragments(textos):
            niveles[piezas[p][0]] = 3
            kinds["fragmentado"] = kinds.get("fragmentado", 0) + 1
        for i, m in enumerate(msgs):
            if m.get("images"):                           # las imágenes no se inspeccionan: no salen
                niveles[i] = 3
                kinds["imagen"] = kinds.get("imagen", 0) + 1
        nivel = max(niveles.values(), default=1)
        if msgs and niveles.get(len(msgs) - 1, 1) == 3:
            sens.record(provider=self.id, op=op, level=3, kinds=kinds, action="bloqueado", messages=len(msgs), judge=juez)
            raise SensitivityBlocked(kinds)
        for (i, campo, x), t in zip(piezas, textos, strict=True):
            lvl = niveles.get(i, 1)
            m = msgs[i]
            if lvl == 3:
                m["content"] = sens.PRIVATE_MARKER
                m.pop("images", None)
                if m.get("tool_calls"):
                    m["tool_calls"] = [{"function": {"name": ((tc or {}).get("function") or {}).get("name", ""),
                                                     "arguments": {"_privado": sens.PRIVATE_MARKER}}} for tc in m["tool_calls"]]
            elif lvl == 2 or pseudonym.MARKER_RX.search(t):   # un literal con forma de marcador también se protege
                if campo == "content":
                    m["content"] = self.desensitize(t, pmap)
                elif campo == "part":
                    m["content"] = [dict(p) for p in m["content"]]
                    m["content"][x]["text"] = self.desensitize(t, pmap)
                else:
                    m["tool_calls"] = [dict(tc) for tc in m["tool_calls"]]
                    fn = dict(m["tool_calls"][x].get("function") or {})
                    fn["arguments"] = self._desensitize_args(fn.get("arguments"), pmap)
                    m["tool_calls"][x]["function"] = fn
        accion = {1: "enviado", 2: "desensibilizado", 3: "enviado con marcadores"}[nivel]
        sens.record(provider=self.id, op=op, level=nivel, kinds=kinds, action=accion, messages=len(msgs), judge=juez)
        self._net(op, f"{sens.NAMES[nivel]} {accion}")
        pmap.save()                                       # solo si hay ámbito de conversación y algo nuevo (cifrado)
        return msgs

    def _desensitize_args(self, args, pmap):
        if isinstance(args, dict):
            return {k: (self.desensitize(v, pmap) if isinstance(v, str) else v) for k, v in args.items()}
        return self.desensitize(args, pmap) if isinstance(args, str) else args

    @staticmethod
    def restore_result(r: ChatResult, pmap: pseudonym.PseudonymMap) -> ChatResult:
        """Restaura en local. Una llamada a herramienta con un marcador DESCONOCIDO se descarta (nombre y motivo en
        `raw["pseudonym_rejected_calls"]`): no se ejecuta nada contra un destino adivinado. Las demás llevan los valores
        reales, así que el permiso posterior se aprueba con el destino real."""
        r.content = pmap.restore(r.content)
        r.thinking = pmap.restore(r.thinking)
        buenas, rechazadas = [], []
        for tc in r.tool_calls or []:
            fn = dict((tc or {}).get("function") or {})
            args, malos = pmap.restore_args(fn.get("arguments"))
            if malos:
                rechazadas.append({"name": str(fn.get("name", "")), "reason": "unknown_marker"})
                continue
            fn["arguments"] = args
            buenas.append({**tc, "function": fn})
        r.tool_calls = buenas
        if rechazadas:
            r.raw = {**(r.raw or {}), "pseudonym_rejected_calls": rechazadas}
        return r

    @staticmethod
    def _cloud_filter(messages):
        """AND-256 (opt-in `ANDROMEDA_PRIVACY_FILTER`): (filtro, mensajes redactados) o (None, messages). Falla cerrado."""
        from . import privacy_filter as pf
        metodo = pf.enabled_method()
        if not metodo:
            return None, messages
        try:
            flt = pf.CloudPrivacyFilter(metodo)
            return flt, flt.prepare(messages).messages
        except pf.PrivacyFilterError as exc:
            raise SensitivityBlocked({"detector": 1}) from exc
        except Exception as exc:                          # noqa: BLE001 — cualquier fallo del detector bloquea el envío
            raise SensitivityBlocked({"detector": 1}) from exc

    # ── contrato ModelProvider ────────────────────────────────────────────────────────────────────────────────────
    async def chat(self, model, messages, *, tools=None, format=None, options=None, keep_alive=None, think=None) -> ChatResult:
        pmap = pseudonym.current_map()
        flt, messages = self._cloud_filter(messages)
        msgs = await self._prepare(messages, "chat", pmap)
        r = await self.inner.chat(model, msgs, tools=tools, format=format, options=options, keep_alive=keep_alive, think=think)
        r = self.restore_result(r, pmap)
        return flt.restore_result(r) if flt else r

    async def stream(self, model, messages, *, tools=None, format=None, options=None, keep_alive=None, think=None) -> AsyncIterator[dict]:
        pmap = pseudonym.current_map()
        flt, messages = self._cloud_filter(messages)
        msgs = await self._prepare(messages, "stream", pmap)
        rs = pseudonym.StreamRestorer(pmap)
        fs = flt.stream_restorer() if flt else None
        async for ev in self.inner.stream(model, msgs, tools=tools, format=format, options=options, keep_alive=keep_alive, think=think):
            msg = ev.get("message") if isinstance(ev, dict) else None
            if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                txt = rs.feed(msg["content"]) + (rs.flush() if ev.get("done") else "")
                if fs:
                    txt = fs.feed(txt) + (fs.flush() if ev.get("done") else "")
                ev = {**ev, "message": {**msg, "content": txt}}
            elif isinstance(ev, dict) and ev.get("done"):
                resto = rs.flush()
                if fs:
                    resto = fs.feed(resto) + fs.flush()
                if resto:
                    yield {"message": {"content": resto}, "done": False}
            yield ev
        resto = rs.flush()
        if fs:
            resto = fs.feed(resto) + fs.flush()
        if resto:
            yield {"message": {"content": resto}, "done": False}

    async def embed(self, model, texts) -> list[list[float]]:
        salida, kinds, nivel = [], {}, 1
        for t in texts:
            lvl, k, _ = await self._level(t)
            nivel = max(nivel, lvl)
            for a, n in k.items():
                kinds[a] = kinds.get(a, 0) + n
            salida.append(self.desensitize(t, pseudonym.PseudonymMap()) if lvl == 2 else t)   # mapa desechable
        if nivel == 3:
            sens.record(provider=self.id, op="embed", level=3, kinds=kinds, action="bloqueado", messages=len(salida))
            raise SensitivityBlocked(kinds)
        sens.record(provider=self.id, op="embed", level=nivel, kinds=kinds,
                    action="desensibilizado" if nivel == 2 else "enviado", messages=len(salida))
        self._net("embed", sens.NAMES[nivel])
        return await self.inner.embed(model, salida)

    async def list_models(self) -> list[str]:
        self._net("list_models")
        return await self.inner.list_models()

    async def show(self, model) -> Capabilities:
        return await self.inner.show(model)

    async def health(self) -> dict:
        try:
            self._net("health")
        except RemoteOffline as exc:
            return {"ok": False, "error": str(exc)}
        return await self.inner.health()

    async def unload(self, model: str) -> bool:
        return await self.inner.unload(model)

    async def loaded(self) -> list[dict]:
        return await self.inner.loaded()
