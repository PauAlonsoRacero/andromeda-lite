"""Orquestación por FASES dentro de una tarea del agente (17-dic, sobre UI6).

Qué resuelve. Hasta UI6 el bucle podía hacer como mucho una bajada automática (step_power.downshift) y una subida al agotar
rondas (step_power.promote). Pau quiere que el orquestador cambie de modelo según lo que pide cada tramo del trabajo:

    sencilla → modelo pequeño · compleja → modelo grande · verificar (ejecutar, medir, informar) → modelo mediano ·
    vuelta a compleja con el informe → salida (redactar la respuesta) → modelo pequeño

Principios (los mismos de NEW-109 y step_power, que se reutilizan aquí en vez de duplicarse):
- Autoridad fuera del LLM. La fase la decide este código con señales deterministas (plan, herramientas de la ronda anterior,
  intentos bloqueados). El modelo nunca pide cambiarse.
- Un solo LLM residente (Lite). Cada cambio descarga y carga: solo se cambia por VELOCIDAD si `model_handoff.estimate` dice que
  compensa con margen; por CALIDAD (subir) solo si quedan rondas y tiempo para aprovecharlo.
- Mismos objetos: mensajes, plan, motor de permisos, aprobaciones y presupuestos no se copian ni se reinician.
- Respaldo: el receptor va envuelto en `FallbackChat`; si falla vuelve UNA vez al anterior y el receptor queda vetado en la tarea.
- Las fases solo RESTRINGEN herramientas (verificar y salida no editan). Nunca conceden nada: `only_tools`, el modo, el motor de
  permisos y las confirmaciones siguen decidiendo qué se ejecuta. Un intento de editar en una fase restringida no se ejecuta y
  fuerza la vuelta a la fase de implementación en el siguiente punto seguro.
- Sin bucles: histéresis entre cambios, tope de cambios por tarea y veto de modelos que fallaron.
- Lo medido y lo estimado se distinguen en cada evento (`fuentes` de la estimación).

Apagado: ANDROMEDA_PHASE_ROUTER=0, cuerpo `phase_routing=false`, modelo fijado, topes explícitos, perfiles, reanudaciones,
planes aprobados o relevo NEW-109 configurado (este último tiene prioridad).
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse

PHASES = ("sencilla", "compleja", "verificar", "salida")
TIER_FOR = {"sencilla": "pequeno", "compleja": "grande", "verificar": "mediano", "salida": "pequeno"}

# Herramientas que EJECUTAN o MIDEN (fase verificar). Son las únicas no-lectura que la fase verificar conserva.
VERIFY_TOOLS = frozenset({"run_command", "cli", "run_analysis", "command_output", "command_stop", "skill_script"})
PLAN_TOOLS = frozenset({"update_plan"})
SKILL_TOOLS = frozenset({"find_skills", "use_skill", "skill_resource", "skill_script"})
RESTRICTED = ("verificar", "salida")

# Señales léxicas del texto del paso actual del plan (es, en, ca). Hipótesis: se calibran con trazas reales.
_VERIFY_RX = re.compile(r"\b(prueba|pruebas|test|tests|pytest|testea|medir|mide|medici[oó]n|benchmark|banco|ejecuta[rd]?|ejecuci[oó]n|"
                        r"verifica[rd]?|verificaci[oó]n|comproba[rd]?|comprueba|valida[rd]?|lint|run|measure|check|proves?|mesura)\b", re.I)
_SALIDA_RX = re.compile(r"\b(resum\w*|redact\w*|respuesta final|entrega\w*|conclusi\w*|summar\w*|write[- ]?up|final answer|"
                        r"explica\w* (el|los) (resultado|cambio)\w*)", re.I)
_COMPLEX_RX = re.compile(r"\b(implement\w*|refactori\w*|dise[ñn]\w*|arquitect\w*|corrig\w*|correg\w*|arregl\w*|depur\w*|optimiz\w*|migr\w*|"
                         r"reescrib\w*|integr\w*|fix\w*|debug\w*|design\w*|build|rewrite|refactor)\b", re.I)

# Hipótesis declaradas (no medidas). Se pueden ajustar sin tocar código.
MIN_GAP_ROUNDS = 2            # histéresis: rondas mínimas entre dos cambios (salvo vuelta forzada por intento bloqueado)
MAX_SWITCHES = 4              # sencilla→compleja→verificar→compleja→salida = 4
PROBE_TIMEOUT_S = 7.0         # sondeo de memoria y capacidades antes de cambiar
CTX_DOWN_LIMIT = 0.8

# ORQ C1 (17-dic): versión del snapshot de decisión y del router. Subir ROUTER_VERSION si cambia la lógica de `decide_features`.
SNAPSHOT_VERSION = 2                                   # v2: feature `step_mixed` (C2)
ROUTER_VERSION = "phase_router/2026-12-17.c2"

# Bajada por RECURSOS (17-dic noche, petición de Pau): si el pequeño/mediano es más lento, se baja igualmente cuando la fase no
# necesita herramientas (salida) o la velocidad no es crítica. Hipótesis declaradas (no medidas), ajustables por entorno:
SLOW_TOLERANCE = 0.5          # verificar/sencilla: se acepta hasta un 50 % más de tiempo estimado del trabajo que queda
OUTPUT_EXTRA_MAX_S = 15.0     # salida: se aceptan hasta 15 s más (recarga + relectura + generar más despacio)          # no se baja si el contexto ya ocupa más del 80 % de la ventana


def classifier_version() -> str:
    """Huella de las reglas del clasificador (regex + niveles + umbrales): el replay avisa si no coincide con la del snapshot."""
    import hashlib
    src = json.dumps([_VERIFY_RX.pattern, _SALIDA_RX.pattern, _COMPLEX_RX.pattern, TIER_FOR, sorted(VERIFY_TOOLS), CTX_DOWN_LIMIT,
                      "mixto"],
                     ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(src.encode()).hexdigest()[:12]


def profiles_version(profiles: dict) -> str:
    """Huella de los perfiles de modelos usados (datos de configuración, no del usuario)."""
    import hashlib
    return hashlib.sha256(json.dumps(profiles or {}, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:12]


def resource_down_enabled() -> bool:
    return os.environ.get("ANDROMEDA_PHASE_RESOURCE_DOWN", "1").strip().lower() not in ("0", "false", "no", "off")


def _float_env(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name, "") or default)
    except ValueError:
        return default
    return v if math.isfinite(v) and v >= 0 else default


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_PHASE_ROUTER", "1").strip().lower() not in ("0", "false", "no", "off")


def _int_env(name: str, default: int) -> int:
    try:
        v = int(os.environ.get(name, "") or default)
    except ValueError:
        return default
    return v if v > 0 else default


# ── señales puras ─────────────────────────────────────────────────────────────────────────────────────────────────────
def current_step(plan: list) -> tuple[int | None, dict | None]:
    items = [i for i in plan or [] if isinstance(i, dict)]
    for want in ("in_progress", "pending"):
        for n, it in enumerate(items):
            if it.get("status") == want:
                return n, it
    return None, None


def step_kind(text: str) -> str:
    """Tipo de un paso del plan por su texto: verificar > salida > compleja > sencilla (el orden importa:
    «generar informe de pruebas» es verificar, no salida)."""
    t = text or ""
    if _VERIFY_RX.search(t):
        return "verificar"
    if _SALIDA_RX.search(t):
        return "salida"
    if _COMPLEX_RX.search(t):
        return "compleja"
    return "sencilla"


@dataclass
class Signals:
    plan: list = field(default_factory=list)
    last_tools: list = field(default_factory=list)      # [(nombre, ok)] de la ronda anterior
    forced: str | None = None                            # fase forzada por un intento bloqueado
    prompt_complex: bool = False                         # el enunciado ya era de varios pasos / edición de código
    rnd: int = 1
    blocked_step: str = ""                               # paso en el que ya se bloqueó una edición: no se vuelve a restringir


def signal_features(s: Signals) -> dict:
    """ORQ C1: features DERIVADAS de las señales, sin texto ni huellas (lo único que `classify_features` necesita). Se guardan en el
    snapshot de cada decisión para poder reproducirla sin contenido."""
    items = [i for i in s.plan or [] if isinstance(i, dict)]
    n, step = current_step(items)
    text = str((step or {}).get("text") or "")
    kind = step_kind(text) if step is not None else None
    return {"rnd": int(s.rnd), "forced": s.forced, "prompt_complex": bool(s.prompt_complex),
            "plan_len": len(items), "all_done": bool(items) and all(i.get("status") == "done" for i in items),
            "step_index": n, "step_kind": kind,
            "pending_after": sum(1 for i in items[(n or 0) + 1:] if i.get("status") != "done") if step is not None else 0,
            "blocked_same_step": bool(s.blocked_step) and step is not None and text == s.blocked_step,
            "step_mixed": kind in RESTRICTED and bool(_COMPLEX_RX.search(text)),
            "tools_ok": sum(1 for _n, ok in s.last_tools if ok is True),
            "tools_failed": sum(1 for _n, ok in s.last_tools if ok is False)}


def classify(s: Signals) -> tuple[str, str]:
    """(fase, motivo). Determinista y explicable; sin modelo."""
    return classify_features(signal_features(s))


def classify_features(f: dict) -> tuple[str, str]:
    """Un solo camino: lo usan el bucle (vía `classify`) y el replay (desde el snapshot)."""
    if f["forced"]:
        return f["forced"], "intento_bloqueado"
    if f["plan_len"] and f["all_done"]:
        return "salida", "plan_completo"
    fails = f["tools_failed"]
    if f["step_index"] is not None:
        kind = f["step_kind"]
        if kind == "salida" and f["pending_after"]:
            kind = "compleja" if f["prompt_complex"] else "sencilla"     # «resumen» a mitad de plan no es la salida
        if kind in RESTRICTED and f["blocked_same_step"]:
            return "compleja", "paso_necesita_editar"
        if kind in RESTRICTED and f["step_mixed"]:
            return "compleja", "paso_mixto"                           # C2: «comprueba y corrige» también edita
        if kind == "verificar":
            return "verificar", "paso_de_verificacion"
        if kind == "salida":
            return "salida", "ultimo_paso_es_redactar"
        if kind == "sencilla" and (f["prompt_complex"] or fails >= 2):
            return "compleja", "errores_recientes" if fails >= 2 else "enunciado_complejo"
        return kind, f"paso_{kind}"
    if fails >= 2:
        return "compleja", "errores_recientes"
    return ("compleja", "enunciado_complejo") if f["prompt_complex"] else ("sencilla", "sin_plan")


def hidden_tools(phase: str, tools: dict) -> set[str]:
    """Herramientas que una fase restringida retira (nombre → read_only). Nunca añade nada."""
    if phase not in RESTRICTED:
        return set()
    keep = PLAN_TOOLS | ({*VERIFY_TOOLS} if phase == "verificar" else set())
    return {n for n, ro in tools.items() if not ro and n not in keep}


# ── niveles de modelo ─────────────────────────────────────────────────────────────────────────────────────────────────
def quality(profiles: dict, model: str, tool_mode: str) -> str:
    """'ok' (medido ≥ umbral) · 'no_medida' · 'insuficiente' (medido por debajo)."""
    from app.agent import model_handoff as mh
    ok, why = mh.quality_ok(profiles, model, tool_mode)
    if ok:
        return "ok"
    return "insuficiente" if why == "calidad_insuficiente" else "no_medida"


def tiers(current: str, start: str, installed, profiles: dict, tool_mode: str, catalog: dict | None = None,
          vetoed: set | None = None) -> dict[str, list[str]]:
    """Candidatos por nivel, en orden de preferencia. Solo locales, con tamaño conocido y sin vetar.
    - grande: ≥ tamaño del modelo de partida, de mayor a menor; calidad medida insuficiente queda fuera (no medida se admite:
      se asume por tamaño y el evento lo dice).
    - mediano: estrictamente entre el más pequeño apto y el grande actual, calidad MEDIDA; el más rápido primero.
    - pequeno: el más pequeño con calidad MEDIDA; después los siguientes.
    """
    from app.agent import model_handoff as mh
    from app.providers.capable_model import _params
    from app.providers.single_model import is_embedding
    if catalog is None:
        from app.models.catalog import CATALOG
        catalog = {m["name"].lower(): m for m in CATALOG}
    vetoed = {str(v).lower() for v in (vetoed or ())}
    pool: dict[str, float] = {}
    for name in sorted({*list(installed or []), current, start} - {None, ""}):
        if mh.is_cloud(name) or is_embedding(name) or name.lower() in vetoed:
            continue
        p = _params(name, catalog)
        if p and math.isfinite(p) and p > 0:
            pool[name] = float(p)
    if not pool:
        return {"grande": [], "mediano": [], "pequeno": []}
    q = {m: quality(profiles, m, tool_mode) for m in pool}
    speed = {m: (mh.gen_tps(profiles, m)[0] or 0.0) for m in pool}
    base = pool.get(start) or pool.get(current) or max(pool.values())
    grande = sorted((m for m, p in pool.items() if p >= base and q[m] != "insuficiente"), key=lambda m: -pool[m])
    medidos = sorted((m for m in pool if q[m] == "ok"), key=lambda m: pool[m])
    pequeno = medidos[:]
    top = pool[grande[0]] if grande else max(pool.values())
    low = pool[medidos[0]] if medidos else 0.0
    mediano = sorted((m for m in medidos if low < pool[m] < top), key=lambda m: (-speed[m], pool[m]))
    return {"grande": grande, "mediano": mediano, "pequeno": pequeno}


def target_for(phase: str, tiers_: dict[str, list[str]], current: str) -> str | None:
    """Modelo preferido para la fase. Si el nivel está vacío, el mediano cae al pequeño y viceversa; el grande nunca cae."""
    order = {"grande": ["grande"], "mediano": ["mediano", "pequeno"], "pequeno": ["pequeno", "mediano"]}[TIER_FOR[phase]]
    for tier in order:
        if tiers_.get(tier):
            return tiers_[tier][0]
    return None


def _size(name: str, catalog: dict | None = None) -> float:
    from app.providers.capable_model import _params
    if catalog is None:
        from app.models.catalog import CATALOG
        catalog = {m["name"].lower(): m for m in CATALOG}
    return float(_params(name, catalog) or 0.0)


def estimate_output(current: str, target: str, *, tokens: float, context_tokens: int, profiles: dict) -> dict:
    """Fase salida: una sola respuesta sin herramientas. Solo compensa si generarla con el pequeño ahorra más que cargarlo y
    releer el contexto (con el mismo margen del 25 %). Con un grande rápido casi nunca compensa, y es lo correcto."""
    from app.agent import model_handoff as mh
    tc, fc = mh.gen_tps(profiles, current)
    te, fe = mh.gen_tps(profiles, target)
    carga, fcarga = mh.load_seconds(profiles, target)
    ptps, fp = mh.prompt_tps(profiles, target)
    out: dict[str, Any] = {"compensa": False, "motivo": "", "ahorro_s": None, "coste_s": None,
                           "fuentes": {"tok_s_actual": fc, "tok_s_salida": fe, "recarga": fcarga, "prefill": fp},
                           "contexto_tokens": int(context_tokens), "tokens_salida": round(tokens)}
    out["tok_s"] = {"actual": tc, "salida": te}
    if None in (tc, te, carga, ptps):
        out["motivo"] = "sin_medicion"
    else:                                                        # cifras siempre a la vista (también si el destino es más lento)
        ahorro = tokens * (1 / tc - 1 / te)
        coste = carga + context_tokens / ptps
        out.update(ahorro_s=round(ahorro, 1), coste_s={"recarga_s": carga, "prefill_s": round(context_tokens / ptps, 1),
                                                         "total": round(coste, 1)})
        if te <= tc:
            out["motivo"] = "no_mas_rapido"
        else:
            out["compensa"] = ahorro > coste * mh.MARGIN
            out["motivo"] = "compensa" if out["compensa"] else "no_compensa"
    out["explicacion"] = (f"Salida con «{target}»: ahorro estimado {out['ahorro_s']} s frente a coste {(out['coste_s'] or {}).get('total')} s."
                          if out["coste_s"] else f"Salida sin cambio ({out['motivo']}).")
    return out


# ── decisión ──────────────────────────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Decision:
    action: str                 # "switch" | "stay"
    phase: str
    reason: str
    target: str | None = None
    kind: str = ""              # "calidad" (subir) | "velocidad" (bajar)
    why: str = ""               # motivo de quedarse


def decide_features(f: dict) -> Decision:
    """Decisión pura a partir de features (bucle y replay comparten este camino)."""
    phase, reason = classify_features(f)
    stay = lambda why: Decision("stay", phase, reason, why=why)           # noqa: E731
    if f["rnd"] < 2:
        return stay("primera_ronda")                                      # la selección inicial ya la hizo auto_model
    if f["switches"] >= f["max_switches"]:
        return stay("tope_de_cambios")
    if f["rnd"] - f["last_switch_rnd"] < f["min_gap"] and reason != "intento_bloqueado":
        return stay("histeresis")
    if f["mode"] != "act":
        return stay("modo_no_act")
    if not f["base_local"]:
        return stay("motor_no_local")
    if f["images"]:
        return stay("imagenes")
    current = f["current"]
    target = target_for(phase, f["tiers"], current)
    if not target:
        return stay("sin_candidato")
    from app.agent.model_handoff import _same
    if _same(target, current):
        return stay("ya_en_su_modelo")
    up = float(f["sizes"].get(target) or 0.0) > float(f["sizes"].get(current) or 0.0)
    if not up and not f["allow_down"]:
        return stay("bajada_desactivada")
    return Decision("switch", phase, reason, target=target, kind="calidad" if up else "velocidad")


class PhaseRouter:
    """Uno por tarea. Se llama en cada punto seguro del bucle (entre rondas, nunca a mitad de una herramienta)."""

    def __init__(self, *, start_model: str, base: str, installed: Callable[[], Any], make_chat: Callable[[str], Any],
                 activate: Callable | None = None, capabilities: Callable | None = None, budget: Callable | None = None,
                 available_gib: Callable[[], float] | None = None, device_gib: float = 0.0, profiles: dict | None = None,
                 allow_down: bool = True, prompt_complex: bool = False, on_switch: Callable[[dict], None] | None = None,
                 busy: Callable[[str, str], bool] | None = None, catalog: dict | None = None):
        from app.agent import model_handoff as mh
        self.start = start_model
        self.base = base
        self._installed = installed
        self.make_chat = make_chat
        self._activate = activate
        self._capabilities = capabilities
        self._budget = budget
        self._available = available_gib
        self.device = float(device_gib or 0.0)
        self.profiles = mh.load_profiles() if profiles is None else profiles
        self.allow_down = bool(allow_down)
        self.prompt_complex = bool(prompt_complex)
        self.on_switch = on_switch
        self._busy = busy
        self.catalog = catalog
        self.phase = "compleja" if prompt_complex else "sencilla"
        self.switches = 0
        self.last_switch_rnd = -99
        self.forced: str | None = None
        self.vetoed: set[str] = set()
        self.history: list[dict] = []
        self._ev_idx = 0
        self.max_switches = _int_env("ANDROMEDA_PHASE_MAX_SWITCHES", MAX_SWITCHES)
        self.min_gap = _int_env("ANDROMEDA_PHASE_MIN_GAP", MIN_GAP_ROUNDS)
        self.hidden: set[str] = set()
        self.note: str = ""
        self._retired_announced = False
        self._lane: tuple[str, str] | None = None       # (fase, modelo) al que se cambió: solo entonces se restringe
        self._plan0: str | None = None
        self._plan_touched = False
        self._cur_step = ""
        self._blocked_step = ""
        self._snap_n = 0                                  # ORQ C1: número de snapshot en la tarea (detecta huecos y duplicados)
        self._last_route: dict | None = None

    # ── herramientas por fase ─────────────────────────────────────────────────────────────────────────────────────────
    def filter_schemas(self, loop, schemas: list[dict]) -> list[dict]:
        """Quita lo que la fase retira y, en fases restringidas, aparca tras `find_tools` lo externo o de skills que no se ha
        usado. Solo cambia la lista en un cambio de fase (el cambio de modelo ya invalida la caché KV del prefijo)."""
        out = [s for s in schemas if s["function"]["name"] not in self.hidden] if self.hidden else list(schemas)
        if not self.hidden:
            return out
        retire = self._retirable(loop, out)
        if not retire:
            return out
        from app.agent import tool_prune as _tp
        parked = [s for s in out if s["function"]["name"] in retire]
        prev = [s for s in (getattr(loop, "_tools_deferred", None) or []) if s["function"]["name"] not in retire]
        loop._tools_deferred = [*prev, *parked]
        out = [s for s in out if s["function"]["name"] not in retire]
        if not any(s["function"]["name"] == _tp.FIND_TOOLS for s in out):
            out.append(_tp.FIND_TOOLS_SCHEMA)
        if not self._retired_announced:
            self._retired_announced = True
            loop._emit(type="tool_retired", phase=self.phase, names=sorted(retire)[:40], count=len(retire))
        return out

    def _retirable(self, loop, schemas: list[dict]) -> set[str]:
        from app.agent import tool_prune as _tp
        active = set(getattr(loop, "_tools_active", set()) or set())
        named = _tp.nombradas(schemas, getattr(loop, "_prompt_usuario", "") or "")
        matches = set((getattr(getattr(loop, "ctx", None), "extra", None) or {}).get("tool_matches") or ())
        reg = getattr(loop, "registry", None)
        out: set[str] = set()
        for s in schemas:
            n = s["function"]["name"]
            if n in active or n in named or n in matches or n in VERIFY_TOOLS or n in PLAN_TOOLS or n == _tp.FIND_TOOLS:
                continue
            t = reg.get(n) if reg is not None else None
            external = n.startswith("mcp__") or bool(getattr(t, "external", False))
            skill = n in SKILL_TOOLS and self.phase == "salida"
            if external or skill:
                out.add(n)
        return out

    def blocked(self, loop, name: str) -> str | None:
        """Mensaje para el modelo si la fase actual retira esa herramienta. Fuerza la vuelta a implementación."""
        if name not in self.hidden:
            return None
        self.forced = "compleja"
        self._blocked_step = self._cur_step
        loop._emit(type="phase_blocked", phase=self.phase, name=name)
        return (f"Error: «{name}» no se usa en la fase de {self.phase}; no se ejecutó. Termina esta respuesta con un informe breve "
                "de lo que has visto: el orquestador vuelve al modelo de implementación en la siguiente ronda.")

    def reset_goal(self) -> None:
        """El usuario cambió el objetivo: la histéresis no debe impedir adaptarse (el tope de cambios se mantiene)."""
        self.last_switch_rnd = -99
        self.forced = None

    # ── punto seguro ──────────────────────────────────────────────────────────────────────────────────────────────────
    def _signals(self, loop, rnd: int) -> Signals:
        plan: list = []
        if getattr(loop, "plan_store", None) is not None:
            try:
                plan = loop.plan_store.get(loop.conv_id) or []
            except Exception:                                     # noqa: BLE001
                plan = []
        from app.agent.model_handoff import plan_fingerprint
        fp = plan_fingerprint(plan)
        if self._plan0 is None:
            self._plan0 = fp                                     # el plan de un turno anterior no dirige esta tarea
        if fp != self._plan0:
            self._plan_touched = True
        if not self._plan_touched:
            plan = []
        _n, step = current_step(plan)
        self._cur_step = str((step or {}).get("text") or "")
        evs = list(getattr(loop, "events", []) or [])
        new = evs[self._ev_idx:]
        self._ev_idx = len(evs)
        tools = [(e.get("name"), e.get("ok")) for e in new if e.get("type") == "tool" and e.get("name")]
        forced, self.forced = self.forced, None
        return Signals(plan=plan, last_tools=tools, forced=forced, prompt_complex=self.prompt_complex, rnd=rnd,
                       blocked_step=self._blocked_step)

    def features(self, loop, sig: Signals, messages: list[dict]) -> dict:
        """ORQ C1: todo lo que decide `decide_features`, como datos (nombres de modelos locales, contadores y booleanos)."""
        f = signal_features(sig)
        current = getattr(loop, "model", "") or ""
        tool_mode = getattr(loop, "tool_mode", "native")
        try:
            tiers_ = tiers(current, self.start, self._installed() or [], self.profiles, tool_mode, self.catalog, self.vetoed)
        except Exception:                                         # noqa: BLE001 — sin niveles no hay candidato (no rompe la ronda)
            tiers_ = {"grande": [], "mediano": [], "pequeno": []}
        names = {current, *sum(tiers_.values(), [])} - {""}
        f.update(current=current, tool_mode=tool_mode, switches=self.switches, max_switches=self.max_switches,
                 last_switch_rnd=self.last_switch_rnd, min_gap=self.min_gap, mode=getattr(loop, "mode", "act"),
                 base_local=urlparse(self.base).hostname in ("127.0.0.1", "localhost", "::1"),
                 images=any(m.get("images") or isinstance(m.get("content"), list) for m in messages),
                 tiers=tiers_, sizes={n: _size(n, self.catalog) for n in sorted(names)}, allow_down=self.allow_down)
        return f

    def decide(self, loop, sig: Signals, messages: list[dict]) -> Decision:
        return decide_features(self.features(loop, sig, messages))

    async def at_safe_point(self, loop, messages: list[dict], rnd: int) -> None:
        sig = self._signals(loop, rnd)
        feats = self.features(loop, sig, messages)
        dec = decide_features(feats)
        prev_phase = self.phase
        lane_before = self._lane
        self._last_route = None
        if dec.action == "stay":
            self._enter_phase(loop, dec.phase, prev_phase, rnd)          # la fase cambia aunque el modelo no lo haga
            if dec.why not in ("ya_en_su_modelo", "primera_ronda"):
                loop._log("state_change", state="phase_stay", phase=dec.phase, reason=dec.reason, why=dec.why)
            self._snapshot(loop, feats, dec)
            await self._refocus(loop, sig, prev_phase)
            return
        ok, detail = await self._switch(loop, messages, dec, rnd)
        for _ in range(2):                                        # no cabe en memoria → el siguiente candidato (ya vetado el que no cabía)
            if ok or detail != "no_cabe_en_memoria":
                break
            loop._log("state_change", state="phase_switch_skipped", phase=dec.phase, to_model=dec.target, why=detail)
            self._snapshot(loop, feats, dec, outcome=self._last_route or {"action": "skip", "why": detail})
            feats = self.features(loop, sig, messages)
            dec = decide_features(feats)
            self._last_route = None
            if dec.action != "switch":
                self._enter_phase(loop, dec.phase, prev_phase, rnd, lane_before)
                self._snapshot(loop, feats, dec)
                await self._refocus(loop, sig, prev_phase)
                return
            ok, detail = await self._switch(loop, messages, dec, rnd)
        self._enter_phase(loop, dec.phase, prev_phase, rnd, lane_before)
        if not ok:
            loop._log("state_change", state="phase_switch_skipped", phase=dec.phase, to_model=dec.target, why=detail)
        self._snapshot(loop, feats, dec, outcome=self._last_route or {"action": "skip", "why": detail})
        await self._refocus(loop, sig, prev_phase)

    def _snapshot(self, loop, feats: dict, dec: Decision, outcome: dict | None = None) -> None:
        """ORQ C1: snapshot SIN contenido de la decisión (features derivadas + decisión + resultado del cambio). Va al registro
        persistente como `state_change` (en incógnito el registro se queda en memoria). Registrar nunca rompe la ronda."""
        self._snap_n += 1
        snap = {"state": "phase_decision", "v": SNAPSHOT_VERSION, "router": ROUTER_VERSION, "classifier": classifier_version(),
                "n": self._snap_n, "start": self.start, "profiles": profiles_version(self.profiles),
                "installed": sorted(str(m) for m in (self._safe_installed() or [])), "vetoed": sorted(self.vetoed),
                "features": feats, "decision": {"action": dec.action, "phase": dec.phase, "reason": dec.reason,
                                                "target": dec.target, "kind": dec.kind, "why": dec.why},
                "outcome": outcome or {"action": "stay"}}
        try:
            payload = {k: v for k, v in snap.items() if k != "state"}
            loop._log("state_change", state="phase_decision", **payload)
        except Exception:                                         # noqa: BLE001
            pass

    def _safe_installed(self):
        try:
            return self._installed()
        except Exception:                                         # noqa: BLE001
            return []

    async def _refocus(self, loop, sig: Signals, prev: str) -> None:
        """Al cambiar de fase, el foco de conectores/CLI se recalcula con el paso actual (léxico + embebedor ya caliente)."""
        if self.phase == prev or not hasattr(loop, "_focus_tools"):
            return
        _n, step = current_step(sig.plan)
        text = str((step or {}).get("text") or "")
        if not text:
            return
        base = getattr(loop, "_prompt_usuario", "") or ""
        loop._prompt_usuario = (base + "\n" + text)[-4000:]
        try:
            await loop._focus_tools()
        finally:
            loop._prompt_usuario = base

    def _enter_phase(self, loop, phase: str, prev: str, rnd: int, lane_before: tuple | None = None) -> None:
        self.phase = phase
        from app.agent.model_handoff import _same
        restrict = (phase in RESTRICTED and self._lane is not None and self._lane[0] == phase
                    and _same(self._lane[1], getattr(loop, "model", "") or ""))
        before = lane_before if lane_before is not None else self._lane
        was_lane = before is not None and before[0] == prev
        if not restrict and self._lane is not None and self._lane[0] != phase:
            self._lane = None
        tools = {}
        reg = getattr(loop, "registry", None)
        if reg is not None and hasattr(reg, "names"):
            for n in reg.names(getattr(loop, "mode", "act")):
                t = reg.get(n)
                tools[n] = bool(getattr(t, "read_only", False))
        self.hidden = hidden_tools(phase, tools) if restrict else set()
        if phase != prev:
            self._retired_announced = False
        from app.observability import prompt_versions as prompts
        pid = {"verificar": "fase.verificar", "salida": "fase.salida"}.get(phase) if restrict else None
        if phase == "compleja" and prev == "verificar" and was_lane:
            pid = "fase.implementar"
        self.note = prompts.text(pid) if pid else ""
        if phase != prev:
            loop._emit(type="phase_route", action="phase", phase=phase, from_phase=prev, model=getattr(loop, "model", None),
                       round=rnd, hidden=len(self.hidden))

    # ── cambio con guardrails ─────────────────────────────────────────────────────────────────────────────────────────
    def _remaining_s(self, loop) -> float | None:
        ms = getattr(loop, "max_seconds", None)
        t0 = getattr(loop, "_t0", None)
        if not ms or t0 is None:
            return None
        return float(ms) - (time.monotonic() - t0)

    def _estimate(self, loop, messages: list[dict], dec: Decision, rnd: int) -> dict:
        from app.agent import model_handoff as mh
        from app.agent.step_power import observed_profiles
        plan = []
        try:
            plan = loop.plan_store.get(loop.conv_id) or [] if getattr(loop, "plan_store", None) is not None else []
        except Exception:                                         # noqa: BLE001
            plan = []
        pending = sum(1 for i in plan if isinstance(i, dict) and i.get("status") != "done") or 1
        outs = [s["tokens_out"] for s in getattr(loop, "spans", []) if s.get("kind") == "llm" and isinstance(s.get("tokens_out"), int)]
        tpr = sum(outs) / len(outs) if outs else mh.DEFAULT_TOKENS_PER_ROUND
        ctx = int(len(json.dumps(messages, ensure_ascii=False, default=str)) / 3.2)
        profiles = observed_profiles(self.profiles, loop.model, getattr(loop, "spans", []))
        if dec.kind == "velocidad" and dec.phase == "salida":
            return estimate_output(loop.model, dec.target, tokens=tpr, context_tokens=ctx, profiles=profiles)
        if dec.kind == "velocidad":
            return mh.estimate(capaz=loop.model, eficiente=dec.target, remaining_rounds=loop.max_rounds - rnd + 1,
                               pending_steps=pending, tokens_per_round=tpr, context_tokens=ctx,
                               tool_mode=getattr(loop, "tool_mode", "native"), profiles=profiles)
        carga, fuente = mh.load_seconds(profiles, dec.target)
        ptps, fp = mh.prompt_tps(profiles, dec.target)
        coste = (carga or 0.0) + (ctx / ptps if ptps else 0.0)
        return {"compensa": None, "motivo": "calidad", "coste_s": {"total": round(coste, 1), "recarga_s": carga},
                "fuentes": {"recarga": fuente, "prefill": fp}, "contexto_tokens": ctx,
                "explicacion": f"Subir a «{dec.target}» para la fase {dec.phase}: coste estimado {round(coste, 1)} s ({fuente})."}

    async def _guard(self, loop, messages: list[dict], dec: Decision, rnd: int) -> tuple[bool, str, dict]:
        if loop.cancel.is_set() or loop._limit_reached():
            return False, "limite_o_cancelado", {}
        mb = getattr(loop, "mailbox", None)
        if mb is not None and hasattr(mb, "pending") and mb.pending():
            return False, "mensajes_pendientes", {}
        if self._busy and self._busy(self.base, loop.model):
            return False, "generacion_ocupada", {}
        if loop.max_rounds - rnd < 1:
            return False, "sin_rondas", {}
        est = self._estimate(loop, messages, dec, rnd)
        if dec.kind == "velocidad":
            if any(s.get("ok") is False for s in getattr(loop, "spans", [])[-3:]) and dec.reason != "plan_completo":
                return False, "errores_recientes", est
            if loop.num_ctx and est.get("contexto_tokens", 0) > CTX_DOWN_LIMIT * loop.num_ctx:
                return False, "contexto_lleno", est
            if not est.get("compensa"):
                ok_rec, why_rec = self._resource_ok(loop, dec, est)
                if not ok_rec:
                    return False, why_rec or est.get("motivo") or "no_compensa", est
        else:
            left = self._remaining_s(loop)
            if left is not None and left < 2 * (est.get("coste_s") or {}).get("total", 0):
                return False, "sin_tiempo", est
        return True, "ok", est

    def _resource_ok(self, loop, dec: Decision, est: dict) -> tuple[bool, str]:
        """Bajar a un modelo MÁS LENTO solo por recursos: la fase no necesita herramientas (salida) o la velocidad no es crítica.
        Nunca sin medición, con pocas rondas o calidad insuficiente; nunca si la penalización no cabe en el tiempo que queda.
        Devuelve (ok, motivo para quedarse: "" = el de la estimación)."""
        from app.agent import model_handoff as mh
        if not resource_down_enabled() or est.get("motivo") not in ("no_mas_rapido", "no_compensa"):
            return False, ""
        ok_q, _w = mh.quality_ok(self.profiles, dec.target, getattr(loop, "tool_mode", "native"))
        if not ok_q:
            return False, ""
        ahorro, coste = est.get("ahorro_s"), (est.get("coste_s") or {}).get("total")
        tc = (est.get("tok_s") or {}).get("capaz") or (est.get("tok_s") or {}).get("actual")
        if ahorro is None or coste is None or not tc:
            return False, ""
        penal = round(coste - ahorro, 1)                          # segundos de más (recarga + relectura + generar más despacio)
        left = self._remaining_s(loop)
        if left is not None and penal > left / 2:
            return False, "sin_tiempo"
        if dec.phase == "salida":
            limite, motivo = _float_env("ANDROMEDA_PHASE_OUTPUT_EXTRA_S", OUTPUT_EXTRA_MAX_S), "salida_sin_herramientas"
        else:
            trabajo = float(est.get("rondas_estimadas") or 0) * float(est.get("tokens_por_ronda") or 0) / float(tc)
            limite, motivo = _float_env("ANDROMEDA_PHASE_SLOW_TOLERANCE", SLOW_TOLERANCE) * trabajo, "velocidad_no_critica"
        if penal > limite:
            return False, "demasiado_lento"
        est["recursos"] = {"motivo": motivo, "penalizacion_s": penal, "limite_s": round(limite, 1)}
        return True, ""

    async def _probe(self, loop, target: str) -> str | None:
        """Memoria (pesos + KV para la ventana actual) y herramientas nativas. None si cabe; si no, el motivo."""
        from app.agent.step_power import fits
        if self._budget is not None:
            b = await self._budget(self.base, target, self.device or None)
            avail = self._available() if self._available else 0.0
            if not fits(b, loop.num_ctx, avail, self.device):
                return "no_cabe_en_memoria"
        if self._capabilities is not None and getattr(loop, "tool_mode", "native") == "native":
            caps = await self._capabilities(self.base, target)
            if not getattr(caps, "tools", False):
                return "sin_herramientas_nativas"
        return None

    async def _switch(self, loop, messages: list[dict], dec: Decision, rnd: int) -> tuple[bool, str]:
        from app.agent.model_handoff import FallbackChat
        ok, why, est = await self._guard(loop, messages, dec, rnd)
        if not ok:
            self._emit_route(loop, dec, "skip", why, est, rnd)
            return False, why
        left = self._remaining_s(loop)
        if left is not None and left <= 0:
            self._emit_route(loop, dec, "skip", "sin_tiempo", est, rnd)
            return False, "sin_tiempo"
        try:
            timeout = min(PROBE_TIMEOUT_S, left) if left is not None else PROBE_TIMEOUT_S
            problem = await asyncio.wait_for(self._probe(loop, dec.target), timeout=timeout)
        except Exception as exc:                                  # noqa: BLE001 — sin sondeo no se cambia
            problem = f"sondeo_{type(exc).__name__}"
        if problem:
            self.vetoed.add(dec.target.lower())                   # no se reintenta en esta tarea
            self._emit_route(loop, dec, "skip", problem, est, rnd)
            return False, problem
        # El sondeo puede consumir el margen que justificaba el cambio.
        left = self._remaining_s(loop)
        if loop._limit_reached() or (left is not None and left <= (est.get("coste_s") or {}).get("total", 0)):
            self._emit_route(loop, dec, "skip", "sin_tiempo", est, rnd)
            return False, "sin_tiempo"
        if loop.cancel.is_set() or (getattr(loop, "mailbox", None) is not None and loop.mailbox.pending()):
            self._emit_route(loop, dec, "skip", "cambio_cancelado", est, rnd)
            return False, "cambio_cancelado"
        old_model, old_chat = loop.model, loop._chat_raw
        t0 = time.monotonic()
        if self._activate is not None:
            try:
                await self._activate(self.base, dec.target)
            except Exception as exc:                              # noqa: BLE001
                self.vetoed.add(dec.target.lower())
                self._emit_route(loop, dec, "skip", f"activar_{type(exc).__name__}", est, rnd)
                return False, "activar_fallo"
        swap_s = round(time.monotonic() - t0, 2)
        if loop.cancel.is_set() or loop._limit_reached() or (getattr(loop, "mailbox", None) is not None and loop.mailbox.pending()):
            self._emit_route(loop, dec, "skip", "cambio_cancelado", est, rnd)
            return False, "cambio_cancelado"
        target = dec.target

        def revert(exc: BaseException) -> None:
            self.vetoed.add(target.lower())
            loop.model = old_model
            loop._emit(type="model_handoff_reverted", from_model=target, to_model=old_model, error=type(exc).__name__)
            loop._log("state_change", state="phase_reverted", from_model=target, to_model=old_model)

        loop._chat_raw = FallbackChat(self.make_chat(target), old_chat, revert)
        loop.model = target
        self.switches += 1
        self.last_switch_rnd = rnd
        self._lane = (dec.phase, target)
        self.history.append({"round": rnd, "phase": dec.phase, "from": old_model, "to": target, "kind": dec.kind})
        self._emit_route(loop, dec, "switch", dec.reason, est, rnd, from_model=old_model, swap_s=swap_s)
        loop._log("state_change", state="phase_switch", phase=dec.phase, from_model=old_model, to_model=target, kind=dec.kind,
                  swap_s=swap_s, switches=self.switches)
        if self.on_switch is not None:
            try:
                self.on_switch({"from_model": old_model, "to_model": target, "reason": f"fase:{dec.phase}"})
            except Exception:                                     # noqa: BLE001
                pass
        return True, "ok"

    def _emit_route(self, loop, dec: Decision, action: str, why: str, est: dict, rnd: int, **extra) -> None:
        short = {k: est.get(k) for k in ("compensa", "motivo", "ahorro_s", "coste_s", "fuentes", "recursos") if k in (est or {})}
        self._last_route = {"action": action, "why": why, "estimate": short}
        loop._emit(type="phase_route", action=action, phase=dec.phase, reason=dec.reason, why=why, kind=dec.kind,
                   from_model=extra.pop("from_model", getattr(loop, "model", None)), to_model=dec.target, round=rnd,
                   estimate=short, text=(est or {}).get("explicacion", ""), **extra)

    def summary(self) -> dict:
        return {"phase": self.phase, "switches": self.switches, "history": list(self.history), "vetoed": sorted(self.vetoed)}


def build(request, *, model: str, base: str, make_chat, capabilities, prompt: str, intent_kind: str = "",
          allow_down: bool = True) -> PhaseRouter | None:
    """Cableado desde routes/agent.py. None si está apagado."""
    if not enabled():
        return None
    from app.agent.model_handoff import is_cloud
    if not model or is_cloud(model):
        return None
    state = request.app.state
    from app.context.kv_budget import model_budget
    from app.providers import multistep
    from app.providers import single_model
    import psutil

    def installed():
        reg = getattr(state, "registry", None)
        return list(getattr(reg, "available_models", None) or [])

    def on_switch(ev):
        state.model_switch = ev

    complex_ = multistep.is_multistep(prompt or "") or intent_kind in ("edit_file",)
    return PhaseRouter(start_model=model, base=base, installed=installed,
                       make_chat=make_chat, activate=single_model.activate, capabilities=capabilities, budget=model_budget,
                       available_gib=lambda: psutil.virtual_memory().available / 2**30,
                       device_gib=float(getattr(getattr(state, "hardware", None), "total_vram_gb", 0) or 0),
                       allow_down=allow_down, prompt_complex=complex_, on_switch=on_switch,
                       busy=single_model.generation_busy)


async def try_at_safe_point(loop, messages: list[dict], rnd: int) -> None:
    """Nunca rompe la tarea: con cualquier fallo se queda en el modelo actual."""
    pr = getattr(loop, "phase_router", None)
    if pr is None:
        return
    try:
        await asyncio.wait_for(pr.at_safe_point(loop, messages, rnd), timeout=PROBE_TIMEOUT_S + 60)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                                      # noqa: BLE001
        loop._emit(type="power_skipped", reason=f"phase_{type(exc).__name__}")
