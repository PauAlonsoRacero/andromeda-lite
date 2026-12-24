"""NEW-109 — relevo capaz → eficiente dentro de UNA tarea del agente: SECUENCIAL, OPCIONAL y apagado de serie.

Lite tiene UN solo LLM activo: el relevo descarga el capaz y carga el eficiente (nunca los dos a la vez). Por eso solo compensa
si las rondas que quedan, multiplicadas por la diferencia de velocidad, pagan la recarga y la relectura del contexto (prefill).

Reglas (CONTRATO del delta v1.4):
- Autoridad fuera del LLM: el modelo no decide cambiarse. Lo decide este código con una estimación explicable y SOLO ocurre si la
  persona lo acepta (`POST /api/agent/jobs/{id}/handoff`) o activó `andromeda_handoff_auto`. Sin `andromeda_handoff_model` no hace nada.
- Cuándo: al terminar la fase de plan (hay plan con pasos pendientes y ya pasó al menos una ronda), con rondas por delante.
- Sin bucles: como mucho UNA propuesta y UN relevo por tarea, nunca de vuelta salvo que el receptor falle (una vez, y se queda).
- El plan, los mensajes, el motor de permisos y las aprobaciones son los MISMOS objetos: nada se transfiere como texto.
- Checkpoint estructurado en el registro de eventos (solo metadatos: modelos, nº de pasos, huella del plan; nunca contenido).
- Reutiliza `inference.single_model.activate` (descarga verificada con keep_alive 0) y el `make_chat` del agente.
- Datos de la estimación: `config/skills/llm/perfiles-modelos.json` (tok/s y éxito medidos por formato de herramientas) y, si existen,
  `eval/results/inference-live-*.json` (MOD-03: carga y prefill medidos). Lo que falta se ESTIMA y se dice («estimado»).
- Solo modelos locales: un nombre de modelo en la nube (…-cloud / :cloud) se rechaza (sin salida remota silenciosa).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import statistics
import time
from pathlib import Path
from typing import Any, Callable

from app.platform_support.paths import bundle_config

RAIZ = bundle_config().parent
PERFILES = bundle_config() / "skills" / "llm" / "perfiles-modelos.json"
RESULTS = RAIZ / "eval" / "results"

ROUNDS_PER_PLAN_ITEM = 2          # rondas por paso pendiente (estimado; se acota con las rondas que quedan)
DEFAULT_TOKENS_PER_ROUND = 350    # salida por ronda si aún no hay llamadas medidas en esta tarea (estimado)
LOAD_GB_PER_S = 1.5               # lectura del modelo desde SSD a memoria unificada/VRAM (estimado, conservador)
PREFILL_FACTOR = 8.0              # tok/s de lectura de prompt ≈ 8 × tok/s de generación si no hay medición (estimado)
MARGIN = 1.25                     # el ahorro debe superar el coste en un 25 %: la estimación tiene error
MIN_REMAINING_ROUNDS = 3
MIN_TOOLS_SUCCESS = 0.9           # éxito medido del eficiente en el MISMO formato de herramientas de la tarea
_CLOUD = re.compile(r"(?:[-:]cloud)$", re.I)

_CONTROLLERS: dict[str, "HandoffController"] = {}


def is_cloud(model: str | None) -> bool:
    return bool(model) and bool(_CLOUD.search(str(model).strip()))


def load_profiles(path: Path = PERFILES) -> dict:
    try:
        return (json.loads(path.read_text(encoding="utf-8")) or {}).get("modelos") or {}
    except (OSError, ValueError):
        return {}


def _same(a: str, b: str) -> bool:
    a, b = (a or "").lower(), (b or "").lower()
    return a == b or a == b + ":latest" or b == a + ":latest"


def _profile(profiles: dict, model: str) -> dict | None:
    return next((v for k, v in (profiles or {}).items() if _same(k, model)), None)


def gen_tps(profiles: dict, model: str) -> tuple[float | None, str]:
    """Mediana de tok/s de generación medidos por suite (perfiles-modelos.json). (None, 'sin_medicion') si no hay."""
    p = _profile(profiles, model)
    vals = [float(c["generacion_tok_s"]) for c in ((p or {}).get("coste") or {}).values()
            if isinstance(c, dict) and isinstance(c.get("generacion_tok_s"), (int, float)) and c["generacion_tok_s"] > 0]
    if not vals:
        return None, "sin_medicion"
    return round(statistics.median(vals), 2), f"medido ({(p or {}).get('fuente') or 'perfiles-modelos.json'})"


def quality_ok(profiles: dict, model: str, tool_mode: str) -> tuple[bool, str]:
    """El eficiente solo recibe la tarea si su éxito con herramientas está MEDIDO en el formato que usa la tarea."""
    p = _profile(profiles, model)
    if p is None:
        return False, "calidad_no_medida"
    fmt = "structured" if tool_mode == "text" else tool_mode
    t = (((p.get("herramientas") or {}).get(fmt) or {}).get("tools") or {})
    if not isinstance(t.get("p"), (int, float)):
        return False, "formato_no_medido"
    return (True, "ok") if t["p"] >= MIN_TOOLS_SUCCESS else (False, "calidad_insuficiente")


def _live_results(model: str, results_dir: Path) -> list[dict]:
    """Ensayos de MOD-03 de ese modelo. Se usan los PEORES (carga en frío, prompt sin caché): tras el relevo no hay nada en caliente."""
    out: list[dict] = []
    try:
        files = sorted(results_dir.glob("inference-live-*.json"))
    except OSError:
        return out
    for f in files:
        try:
            rep = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for r in rep.get("results") or []:
            if _same(str(r.get("model")), model):
                out += [t for t in r.get("trials") or [] if isinstance(t, dict)] or [r.get("median") or {}]
    return out


def _bytes_estimate(p: dict | None) -> float | None:
    if not p:
        return None
    m = re.match(r"\s*([\d.]+)\s*B", str(p.get("parametros") or ""))
    if not m:
        return None
    q = str(p.get("cuantizacion") or "").lower()
    bits = 4.5 if ("4" in q) else 8.5 if ("8" in q) else 16.0
    return float(m.group(1)) * 1e9 * bits / 8 * 1.05


def load_seconds(profiles: dict, model: str, results_dir: Path = RESULTS) -> tuple[float | None, str]:
    """Recarga del eficiente: medida por MOD-03 (load_ms de inference_bench) o estimada por tamaño / LOAD_GB_PER_S."""
    vals = [r["load_ms"] for r in _live_results(model, results_dir) if isinstance(r.get("load_ms"), (int, float)) and r["load_ms"] > 0]
    if vals:
        return round(max(vals) / 1000, 2), "medido (peor ensayo, eval.inference_bench)"   # la mediana incluye cargas en caliente
    b = _bytes_estimate(_profile(profiles, model))
    if b is None:
        return None, "sin_dato"
    return round(b / (LOAD_GB_PER_S * 1e9), 2), f"estimado (tamaño / {LOAD_GB_PER_S} GB/s)"


def prompt_tps(profiles: dict, model: str, results_dir: Path = RESULTS) -> tuple[float | None, str]:
    vals = [r["prompt_tokens_per_s"] for r in _live_results(model, results_dir)
            if isinstance(r.get("prompt_tokens_per_s"), (int, float)) and r["prompt_tokens_per_s"] > 0]
    if vals:
        return round(min(vals), 1), "medido (peor ensayo, eval.inference_bench)"   # los demás reutilizan la caché de prompt
    g, _ = gen_tps(profiles, model)
    return (round(g * PREFILL_FACTOR, 1), f"estimado ({PREFILL_FACTOR:g} × generación)") if g else (None, "sin_dato")


def estimate(*, capaz: str, eficiente: str, remaining_rounds: int, pending_steps: int, tokens_per_round: float,
             context_tokens: int, tool_mode: str = "native", profiles: dict | None = None, results_dir: Path = RESULTS) -> dict:
    """¿Compensa el relevo? Devuelve cifras, fuentes y una explicación en lenguaje llano. Determinista y sin red."""
    profiles = load_profiles() if profiles is None else profiles
    rondas = max(0, min(int(remaining_rounds), int(pending_steps) * ROUNDS_PER_PLAN_ITEM))
    tc, fc = gen_tps(profiles, capaz)
    te, fe = gen_tps(profiles, eficiente)
    carga, fcarga = load_seconds(profiles, eficiente, results_dir)
    ptps, fp = prompt_tps(profiles, eficiente, results_dir)
    out: dict[str, Any] = {"capaz": capaz, "eficiente": eficiente, "rondas_estimadas": rondas, "tokens_por_ronda": round(tokens_per_round),
                           "contexto_tokens": int(context_tokens), "tok_s": {"capaz": tc, "eficiente": te},
                           "fuentes": {"tok_s_capaz": fc, "tok_s_eficiente": fe, "recarga": fcarga, "prefill": fp},
                           "compensa": False, "motivo": "", "ahorro_s": None, "coste_s": None}
    if tc is not None and te is not None and carga is not None and ptps is not None:     # cifras siempre a la vista, compense o no
        ahorro = rondas * tokens_per_round * (1 / tc - 1 / te)
        prefill = context_tokens / ptps
        out.update(ahorro_s=round(ahorro, 1), coste_s={"recarga_s": carga, "prefill_s": round(prefill, 1), "total": round(carga + prefill, 1)})
    ok_cal, por_cal = quality_ok(profiles, eficiente, tool_mode)
    if is_cloud(eficiente) or is_cloud(capaz):
        out["motivo"] = "modelo_en_la_nube"
    elif _same(capaz, eficiente):
        out["motivo"] = "mismo_modelo"
    elif rondas < MIN_REMAINING_ROUNDS:
        out["motivo"] = "pocas_rondas"
    elif tc is None or te is None:
        out["motivo"] = "sin_medicion_velocidad"
    elif te <= tc:
        out["motivo"] = "no_mas_rapido"
    elif not ok_cal:
        out["motivo"] = por_cal
    elif out["coste_s"] is None:
        out["motivo"] = "sin_dato_recarga"
    else:
        out["compensa"] = out["ahorro_s"] > out["coste_s"]["total"] * MARGIN
        out["motivo"] = "compensa" if out["compensa"] else "no_compensa"
    out["explicacion"] = explain(out)
    return out


def explain(e: dict) -> str:
    if e.get("coste_s") and e.get("motivo") in ("compensa", "no_compensa"):
        c = e["coste_s"]
        return (f"Pasar de «{e['capaz']}» a «{e['eficiente']}» para ~{e['rondas_estimadas']} rondas: ahorro estimado {e['ahorro_s']} s "
                f"({e['tok_s']['capaz']} → {e['tok_s']['eficiente']} tok/s) frente a {c['total']} s de coste "
                f"(recarga {c['recarga_s']} s · {e['fuentes']['recarga']}; releer {e['contexto_tokens']} tokens {c['prefill_s']} s · "
                f"{e['fuentes']['prefill']}). Solo un modelo cargado: el actual se descarga. "
                + ("Compensa." if e["compensa"] else "No compensa con margen del 25 %."))
    return f"Sin relevo ({e.get('motivo')})."


def plan_fingerprint(plan: list) -> str:
    return hashlib.sha256(json.dumps(plan or [], sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


class FallbackChat:
    """Chat del receptor; si falla (no por cancelación), vuelve UNA vez al capaz y se queda en él (reanuda en el mismo punto)."""

    def __init__(self, primary, fallback, on_revert: Callable[[BaseException], None]):
        self.primary, self.fallback, self.on_revert = primary, fallback, on_revert
        self.reverted = False

    async def __call__(self, msgs, opts):
        if self.reverted:
            return await self.fallback(msgs, opts)
        try:
            return await self.primary(msgs, opts)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                                  # noqa: BLE001 — el receptor cayó: se reanuda con el capaz
            from app.platform_support.cancel import Cancelled
            if isinstance(exc, Cancelled):
                raise
            self.reverted = True
            self.on_revert(exc)
            return await self.fallback(msgs, opts)


class HandoffController:
    """Una por tarea. Estados: idle → proposed → (accepted) → done | reverted; o skipped/declined (definitivos)."""

    FINAL = ("done", "reverted", "skipped", "declined")

    def __init__(self, *, capaz: str, eficiente: str, auto: bool, make_chat: Callable[[str], Any], base: str = "",
                 activate: Callable | None = None, profiles: dict | None = None, results_dir: Path = RESULTS,
                 job_id: str = "", on_switch: Callable[[dict], None] | None = None):
        self.capaz, self.eficiente, self.auto = capaz, eficiente, bool(auto)
        self.make_chat, self.base, self.job_id = make_chat, base, job_id
        self._activate = activate
        self.profiles = load_profiles() if profiles is None else profiles
        self.results_dir = results_dir
        self.on_switch = on_switch
        self.state = "idle"
        self.decision: bool | None = None
        self.proposal: dict | None = None
        self.evaluations = 0

    # ── decisión humana ──────────────────────────────────────────────────
    def respond(self, accept: bool) -> bool:
        """Respuesta de la persona a la propuesta. False si no hay propuesta abierta."""
        if self.state != "proposed":
            return False
        self.decision = bool(accept)
        return True

    def status(self) -> dict:
        return {"state": self.state, "capaz": self.capaz, "eficiente": self.eficiente, "auto": self.auto,
                "proposal": self.proposal}

    # ── punto seguro del bucle ───────────────────────────────────────────
    def _inputs(self, loop, messages: list[dict], rnd: int) -> dict | None:
        plan = []
        if getattr(loop, "plan_store", None) is not None:
            try:
                plan = loop.plan_store.get(loop.conv_id) or []
            except Exception:                                     # noqa: BLE001
                plan = []
        pending = sum(1 for it in plan if isinstance(it, dict) and it.get("status") in ("pending", "in_progress"))
        if not plan or not pending or rnd < 2:
            return None                                           # la fase de plan aún no terminó
        outs = [s["tokens_out"] for s in getattr(loop, "spans", []) if s.get("kind") == "llm" and isinstance(s.get("tokens_out"), int)]
        tpr = statistics.mean(outs) if outs else DEFAULT_TOKENS_PER_ROUND
        ctx = int(len(json.dumps(messages, ensure_ascii=False, default=str)) / 3.2)
        return {"plan": plan, "pending": pending, "remaining": loop.max_rounds - rnd + 1, "tpr": tpr, "ctx": ctx}

    def _estimate(self, loop, inp: dict) -> dict:
        self.evaluations += 1
        return estimate(capaz=self.capaz, eficiente=self.eficiente, remaining_rounds=inp["remaining"], pending_steps=inp["pending"],
                        tokens_per_round=inp["tpr"], context_tokens=inp["ctx"], tool_mode=getattr(loop, "tool_mode", "native"),
                        profiles=self.profiles, results_dir=self.results_dir)

    async def at_safe_point(self, loop, messages: list[dict], rnd: int) -> None:
        if self.state in self.FINAL or getattr(loop, "mode", "") == "plan" or not _same(getattr(loop, "model", ""), self.capaz):
            return
        if self.state == "proposed":
            if self.decision is None:
                return
            if self.decision is False:
                self.state = "declined"
                loop._emit(type="model_handoff_declined", from_model=self.capaz, to_model=self.eficiente)
                return
            inp = self._inputs(loop, messages, rnd)
            est = self._estimate(loop, inp) if inp else None
            if not est or not est["compensa"]:                      # aceptada tarde: con lo que queda ya no compensa
                self.state = "skipped"
                loop._emit(type="model_handoff_expired", from_model=self.capaz, to_model=self.eficiente,
                           reason=(est or {}).get("motivo") or "sin_plan")
                return
            await self._switch(loop, messages, inp, est, auto=False)
            return
        inp = self._inputs(loop, messages, rnd)
        if inp is None:
            return
        est = self._estimate(loop, inp)
        if not est["compensa"]:
            self.state = "skipped"                                 # se evalúa UNA vez por tarea: sin bucles de propuestas
            loop._log("state_change", state="handoff_skipped", reason=est["motivo"])
            return
        if self.auto:
            await self._switch(loop, messages, inp, est, auto=True)
            return
        self.state, self.proposal = "proposed", est
        loop._emit(type="model_handoff_proposal", from_model=self.capaz, to_model=self.eficiente, estimate=est,
                   text=est["explicacion"], respond_at=f"/api/agent/jobs/{self.job_id}/handoff" if self.job_id else None)

    async def _switch(self, loop, messages: list[dict], inp: dict, est: dict, *, auto: bool) -> None:
        old_chat = loop._chat_raw
        checkpoint = {"from_model": self.capaz, "to_model": self.eficiente, "auto": auto, "plan_items": len(inp["plan"]),
                      "pending": inp["pending"], "messages": len(messages), "plan_sha": plan_fingerprint(inp["plan"])}
        loop._log("state_change", state="handoff", **checkpoint)        # checkpoint recuperable (solo metadatos)
        t0 = time.monotonic()
        unloaded: list = []
        if self._activate is not None:
            try:
                r = await self._activate(self.base, self.eficiente)
                unloaded = list((r or {}).get("descargados") or [])
            except Exception as exc:                              # noqa: BLE001 — sin activar no hay relevo
                self.state = "skipped"
                loop._emit(type="model_handoff_failed", from_model=self.capaz, to_model=self.eficiente, error=type(exc).__name__)
                return
        swap_s = round(time.monotonic() - t0, 2)

        def _revert(exc: BaseException) -> None:
            self.state = "reverted"
            loop.model = self.capaz
            loop._emit(type="model_handoff_reverted", from_model=self.eficiente, to_model=self.capaz, error=type(exc).__name__)
            loop._log("state_change", state="handoff_reverted", from_model=self.eficiente, to_model=self.capaz)

        loop._chat_raw = FallbackChat(self.make_chat(self.eficiente), old_chat, _revert)
        loop.model = self.eficiente
        self.state = "done"
        ev = {"from_model": self.capaz, "to_model": self.eficiente, "auto": auto, "unloaded": unloaded, "swap_s": swap_s,
              "estimate": est, "checkpoint": checkpoint}
        loop._emit(type="model_handoff", **ev)
        if self.on_switch is not None:
            try:
                self.on_switch(ev)
            except Exception:                                     # noqa: BLE001
                pass


MAX_CONTROLLERS = 64              # acotado: las tareas viejas salen solas (no hace falta desregistrar al terminar)


def register(job_id: str, ctl: HandoffController) -> None:
    if job_id:
        _CONTROLLERS.pop(job_id, None)
        _CONTROLLERS[job_id] = ctl
        while len(_CONTROLLERS) > MAX_CONTROLLERS:
            _CONTROLLERS.pop(next(iter(_CONTROLLERS)))


def unregister(job_id: str) -> None:
    _CONTROLLERS.pop(job_id, None)


def get(job_id: str) -> HandoffController | None:
    return _CONTROLLERS.get(job_id)


def from_settings(settings, *, model: str, installed, tool_mode: str, make_chat, base: str, job_id: str,
                  on_switch=None) -> HandoffController | None:
    """Controlador solo si hay modelo eficiente configurado, instalado, local y distinto del actual. None = sin relevo (de serie)."""
    from app.platform_support.flags import get_flag, get_value
    efi = (get_value(settings, "andromeda_handoff_model") or "").strip()
    if not efi or _same(efi, model) or is_cloud(efi) or is_cloud(model):
        return None
    ins = list(installed or [])
    if ins and not any(_same(efi, m) for m in ins):
        return None
    from app.providers import single_model
    return HandoffController(capaz=model, eficiente=efi, auto=get_flag(settings, "andromeda_handoff_auto"), make_chat=make_chat,
                             base=base, activate=single_model.activate, job_id=job_id, on_switch=on_switch)
