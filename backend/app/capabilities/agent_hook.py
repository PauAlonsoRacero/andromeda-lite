"""agent_hook.py — cableado del enrutador de capacidades al bucle del agente (`routes/agent.py`).

Principios (coherencia con lo que ya existía):
  · SOLO AÑADE: el router de skills (ECO-02, BM25) y «/nombre» siguen mandando; el de capacidades suma coincidencias semánticas,
    pregunta cuando faltan entradas y deja una sugerencia cuando el modelo debe pedir el cuerpo con `use_skill`.
  · Nada sale de la máquina: embeddings del Ollama local; sin embeddings se degrada a BM25 (nunca a vectores falsos).
  · Solo metadatos en el registro de decisiones (ids, resultado, motivo): jamás el texto del usuario. En incógnito no se escribe nada.
  · Apagable: `ANDROMEDA_CAPABILITY_ROUTER=0`.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import threading
from pathlib import Path

from app.platform_support.fsutil import atomic_write_text

from . import registry as R
from .decision import RISK_THRESHOLDS, CapabilityDecision, RouterContext, route_capabilities
from .embedder import ClientEmbedder, Embedder, VersionedIndex
from .filters import FilterPolicy
from .lifecycle import CapabilityFeedback
from .retrieval import HybridRetriever

PLATFORM = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
EMB_TTL_S = 120.0


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_CAPABILITY_ROUTER", "1") != "0"


class CapabilityHub:
    """Un concentrador por aplicación (`app.state.capability_hub`): registro, índice denso y retroalimentación."""

    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir) / "capabilities"
        self.registry = R.CapabilityRegistry()
        self.feedback = CapabilityFeedback()
        self._index_lock = threading.Lock()
        self._emb: tuple[float, Embedder | None, str] = (0.0, None, "")
        self._retr: dict[tuple[str, bool], HybridRetriever] = {}
        self.last_error: str | None = None

    # ── embebedor compartido (Ollama local) ─────────────────────────────────
    def warm_local(self, base):
        from urllib.parse import urlparse
        ts, emb, endpoint = self._emb
        if (endpoint == base and urlparse(base).hostname in ("localhost", "127.0.0.1", "::1")
                and time.monotonic() - ts < EMB_TTL_S and enabled()):
            return emb
        return None

    async def embedder(self, base: str) -> Embedder | None:
        ts, emb, b = self._emb
        if time.monotonic() - ts < EMB_TTL_S and b == base:
            return emb
        emb = None
        try:
            from app.memory import embeddings as me
            cli = me.EmbedClient(base)
            nombre = me.choose_model(await asyncio.wait_for(cli.list_installed(), 3.0), forced=os.environ.get("ANDROMEDA_EMBED_MODEL") or None)
            if nombre:
                cli = me.EmbedClient(base, nombre)
                v = await asyncio.wait_for(cli.embed_one("prueba", "query"), 8.0)
                if v is not None:
                    emb = ClientEmbedder(cli, asyncio.get_running_loop(), dim=len(v))
        except Exception as e:                                # noqa: BLE001 — sin embeddings: BM25
            self.last_error = f"{type(e).__name__}"
        self._emb = (time.monotonic(), emb, base)
        return emb

    def thresholds(self, embedder_key: str | None = None) -> dict:
        """Umbrales por riesgo. `thresholds.json` admite el formato plano (valores para todos) y `{"by_embedder": {clave: {riesgo: valor}}}`
        (calibrados por modelo de embeddings con `python -m eval.capacidades_eval --calibrar`): lo específico del embedder manda."""
        t = dict(RISK_THRESHOLDS)
        try:
            raw = json.loads((self.dir / "thresholds.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return t
        if not isinstance(raw, dict):
            return t
        by = raw.get("by_embedder") if isinstance(raw.get("by_embedder"), dict) else {}
        validas = set(RISK_THRESHOLDS) | {"margin"}                      # «margin»: margen mínimo entre 1.ª y 2.ª candidata (0 = desactivado)
        t.update({k: float(v) for k, v in raw.items() if k in validas and isinstance(v, (int, float))})
        if embedder_key:
            # clave exacta (con digest) o, si el modelo se actualizó, la del mismo proveedor|modelo (se recalibra con --calibrar)
            sel = by.get(embedder_key) if isinstance(by.get(embedder_key), dict) else next(
                (v for k, v in by.items() if isinstance(v, dict) and k.split("|")[:2] == embedder_key.split("|")[:2]), None)
            if sel:
                t.update({k: float(v) for k, v in sel.items() if k in validas and isinstance(v, (int, float))})
        return t

    def sync_registry(self, *, skills=(), subagents=(), mcp_tools=(), exclusions: set[str] = frozenset()) -> dict:
        caps_sk = []
        for sk in skills:
            c = R.from_skill(sk)
            try:
                from app.skills import policy as sp
                if not sp.model_may_invoke(sk):                # «solo del usuario»: el enrutador nunca la activa por su cuenta
                    c.enabled = False
            except Exception:                                  # noqa: BLE001
                pass
            if c.id in exclusions or c.id.split(":", 1)[-1] in exclusions:
                c.enabled = False
            caps_sk.append(c)
        st = {"skill": self.registry.sync_kind("skill", caps_sk)}
        st["subagent"] = self.registry.sync_kind("subagent", [R.from_subagent(s) for n, s in dict(subagents).items() if not str(n).startswith("skill-")])
        st["mcp_tool"] = self.registry.sync_kind("mcp_tool", [R.from_mcp_tool(t.server_id, t.name, t.description, schema=getattr(t, "input_schema", None))
                                                              for t in mcp_tools if t.server_id != "builtin-fs"])
        return st

    async def decide(self, base: str, query: str, *, incognito: bool = False, project: str = "", request_id: str = "", blocked: set[str] = frozenset(),
                     provided: dict | None = None) -> CapabilityDecision:
        from copy import copy
        # A concurrent chat may rebuild the shared catalog while Ollama responds.
        registry = copy(self.registry)
        registry._caps = self.registry._caps.copy()
        registry.overlay = self.registry.overlay.copy()
        emb = await self.embedder(base)
        key = emb.key if emb else "bm25"
        cache_key = (key, incognito)
        ret = self._retr.get(cache_key)
        if ret is None:
            idx = await asyncio.to_thread(VersionedIndex, "capabilities", None if (incognito or emb is None) else self.dir / "index.json")
            ret = self._retr[cache_key] = HybridRetriever(emb, idx if emb else None)
        ctx = RouterContext(registry, ret, FilterPolicy(blocked_ids=set(blocked), platform=PLATFORM, project=project), thresholds=self.thresholds(key if emb else None))

        expired = threading.Event()

        def _run() -> CapabilityDecision:
            try:
                if ret.index is not None:
                    # Do not let two jobs interleave index updates, or queue inference behind an index rebuild.
                    if self._index_lock.acquire(blocking=False):
                        try:
                            ret.sync(registry)
                            snapshot = copy(ret.index)
                            snapshot.rows = ret.index.rows.copy()
                            ctx.retriever = HybridRetriever(emb, snapshot)
                        finally:
                            self._index_lock.release()
                    else:
                        ctx.retriever = HybridRetriever(None)
                if expired.is_set():
                    return CapabilityDecision(request_id=request_id)
                return route_capabilities(query, ctx, request_id=request_id, provided_inputs=provided)
            except Exception:                                  # noqa: BLE001 — embeddings caídos a mitad: BM25 y sin índice denso
                self.last_error = "embeddings"
                ctx.retriever = HybridRetriever(None)
                d = route_capabilities(query, ctx, request_id=request_id, provided_inputs=provided)
                d.reason += " · degradado a BM25 (embeddings no disponibles)"
                return d

        try:
            return await asyncio.wait_for(asyncio.to_thread(_run), timeout=1.2)
        except asyncio.TimeoutError:
            expired.set()
            fallback = RouterContext(registry, HybridRetriever(None), ctx.policy, thresholds=self.thresholds())
            decision = await asyncio.to_thread(route_capabilities, query, fallback, request_id=request_id, provided_inputs=provided)
            decision.reason += " · BM25 por latencia del índice"
            return decision

    def record(self, d: CapabilityDecision, *, incognito: bool) -> None:
        """Solo metadatos (ids, resultado, motivo, K): nunca el texto del usuario."""
        if incognito or d.outcome == "NINGUNA" and not d.discarded:
            return
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "id": d.request_id, "outcome": d.outcome, "cap": d.capability_id, "k": d.k,
                   "delivery": d.delivery_mode, "reason": d.reason[:300]}
            with (self.dir / "decisions.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def save_feedback(self) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.dir / "feedback.json", json.dumps({k: {"verdicts": r.verdicts, "state": r.state, "announced": r.announced,
                                                                         "loaded": r.loaded} for k, r in self.feedback.recs.items()}))
        except OSError:
            pass


def hub_for(app, data_dir) -> CapabilityHub:
    h = getattr(app.state, "capability_hub", None)
    if h is None:
        h = app.state.capability_hub = CapabilityHub(data_dir)
    return h


def last_user_text(msgs: list) -> str:
    u = next((m for m in reversed(msgs) if m.get("role") == "user"), None)
    c = (u or {}).get("content", "")
    return c if isinstance(c, str) else " ".join(x.get("text", "") for x in c if isinstance(x, dict))


async def plan_turn(request, base: str, msgs: list, body: dict, data_dir, *, sk_reg, subagent_profiles=None) -> CapabilityDecision | None:
    """Decisión de capacidades del turno. None si está apagado o si no hay nada que enrutar. Nunca tumba el agente."""
    if not enabled() or sk_reg is None:
        return None
    try:
        q = last_user_text(msgs).strip()
        if not q or q.startswith("/"):                         # «/nombre» ya lo resuelve el router de skills: decisión del usuario
            return None
        hub = hub_for(request.app, data_dir)
        from app.skills.router import SkillExclusions
        conv = str(body.get("conversation_id") or body.get("conv_id") or "agent")
        proj = str(body.get("project_id") or "")
        excl = SkillExclusions(data_dir).excluded_for(conv=conv, project=proj or None)
        mgr = getattr(request.app.state, "mcp_manager", None)
        hub.sync_registry(skills=list(sk_reg.skills.values()), subagents=subagent_profiles or {}, exclusions=excl,
                          mcp_tools=list(mgr.tools) if mgr is not None and body.get("capability_mcp") else [])
        from app.skills.loader import format_matches, skill_modes
        blocked = set(excl)
        for sk in sk_reg.skills.values():
            if not format_matches(sk, q) or (body.get("app_mode") in ("chat","code") and body["app_mode"] not in skill_modes(sk)):
                blocked.add(sk.id)
        d = await hub.decide(base, q, incognito=bool(body.get("incognito")), project=proj, request_id=str(body.get("request_id") or conv),
                             blocked={f"skill:{x}" for x in blocked})
        if d.capability_id in {f"skill:{x}" for x in blocked}:
            return None
        # Low-confidence embeddings alone must not pick a format or plugin for an ordinary chat.
        if (d.capability_id or "").startswith("skill:") and d.confidence < 0.40:
            from app.skills.router import explain
            sk = sk_reg.get(d.capability_id[6:])
            generic = {"redacta","escribe","haz","genera","quiero","dame","crea","write","make","create"}
            terms = explain(sk,q)[1] if sk else []
            if len(set(terms)-generic) < 2:
                d = CapabilityDecision(request_id=d.request_id, reason="coincidencia débil sin apoyo léxico",
                                       discarded=[{"id":d.capability_id,"reason":"weak"}])
        hub.record(d, incognito=bool(body.get("incognito")))
        return d
    except Exception:                                          # noqa: BLE001 — la ayuda nunca tumba la tarea
        return None


def merge_into_skill_decision(skill_decision, cap: CapabilityDecision | None, sk_reg, *, max_skills: int = 1) -> tuple[str, dict | None]:
    """Suma al router de skills la coincidencia semántica y devuelve (sugerencia de sistema o '', resumen para la traza).
    · ROUTE a una skill con entrega automática y hueco libre → se activa (mismo mecanismo y presupuesto que el router de skills).
    · ROUTE con entrega bajo demanda → una línea: «llama a use_skill(nombre)».  · CLARIFY → pide los datos que faltan antes de actuar."""
    if cap is None or cap.outcome == "NINGUNA":
        return "", None
    resumen = {"outcome": cap.outcome, "capability": cap.capability_id, "k": cap.k, "delivery": cap.delivery_mode, "reason": cap.reason[:240],
               "missing": cap.missing_inputs}
    if cap.outcome == "CLARIFY":
        return (f"Antes de usar «{cap.capability_id}» faltan datos obligatorios: {', '.join(cap.missing_inputs)}. "
                "Pregúntaselos al usuario y no actúes hasta tenerlos."), resumen
    if not cap.capability_id or not cap.capability_id.startswith("skill:"):
        if cap.capability_id and cap.capability_id.startswith("agent:"):
            return f"Existe el subagente «{cap.capability_id[6:]}» que encaja con esta petición (úsalo con subagent_run si conviene).", resumen
        return "", resumen
    sid = cap.capability_id[6:]
    sk = sk_reg.get(sid)
    if sk is None:
        return "", None
    if skill_decision is not None and any(s.id == sid for s in skill_decision.selected):
        return "", resumen                                      # ya activada por el router de skills: no se duplica
    if cap.delivery_mode == "on_demand" or skill_decision is None or len(skill_decision.selected) >= max_skills:
        return f"La skill «{sk.name}» encaja con esta petición: si no tienes sus instrucciones, llama a use_skill({sk.name}).", resumen
    from app.skills import spec
    from app.skills.router import Selection
    remaining = skill_decision.budget.get("max_tokens",5000) - skill_decision.budget.get("used_tokens",0)
    if remaining <= 0 or (skill_decision.selected and spec.est_tokens(sk.body)>remaining):
        return "", resumen
    t = min(spec.est_tokens(sk.body), remaining)
    skill_decision.selected.append(Selection(sk.id, sk.name, "capability", 0, [], t, sk.plugin, False))
    skill_decision.budget["used_tokens"] = skill_decision.budget.get("used_tokens", 0) + t
    return "", resumen
