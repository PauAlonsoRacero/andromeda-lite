"""layers.py — orden estable de capas (§4.3-4) y presupuesto por capas (§4.3-5).

Orden (de lo más estable a lo más volátil, para que el prefijo sea cacheable por Ollama):
  ① system fijo → ② esquemas de herramientas → ③ instrucciones → ④ índice de memoria →
  ⑤ metadatos de skills → ⑥ mapa de símbolos → ⑦ historial → ⑧ turno actual (+ lo recuperado).
Prohibido meter datos volátiles (hora, contadores, recuerdos recién recuperados) en ①–⑤.

Presupuesto (PROPUESTA INICIAL a calibrar con las evals; no procede de ninguna fuente): sistema+herramientas
≤ 10 %, instrucciones+memoria+skills ≤ 15 %, proyecto/mapa ≤ 10 %, recuperado ≤ 20 %, reserva de respuesta
≥ 20 %, el resto historial. Si una capa se pasa se recorta ESA capa con su recortador; el historial no paga
por las demás.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field

LAYER_ORDER = ("system", "tools", "instructions", "memory_index", "skills", "symbol_map", "history", "turn")
STABLE_LAYERS = LAYER_ORDER[:5]            # ①–⑤: sin datos volátiles
# grupos del presupuesto: nombre → (capas, fracción máxima de num_ctx)
BUDGET = {
    "sistema": (("system", "tools"), 0.10),
    "instrucciones": (("instructions", "memory_index", "skills"), 0.15),
    "proyecto": (("symbol_map",), 0.10),
    "recuperado": (("retrieved",), 0.20),
}
RESERVE_FRACTION = 0.20                    # respuesta: 15–25 %
RESERVE_MIN, RESERVE_MAX = 0.15, 0.25
TRIM_MARK = "\n… [recortado por presupuesto de contexto]"

Estimator = Callable[[str], int]


class LayerError(ValueError):
    pass


def trim_text(text: str, max_tokens: int, est: Estimator) -> str:
    """Recortador de texto: conserva el principio (lo más importante suele ir primero)."""
    if est(text) <= max_tokens:
        return text
    lo, hi = 0, len(text)
    while lo < hi:                                         # búsqueda binaria sobre caracteres
        mid = (lo + hi + 1) // 2
        if est(text[:mid] + TRIM_MARK) <= max_tokens:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + TRIM_MARK if lo else ""


# R1 (auditoría 3-dic): histéresis del recorte. Quitar 1 mensaje por turno desplaza TODO el historial y rompe el prefijo KV de
# Ollama en cada turno; se recorta por bloques. Los puntos de corte posibles son «el primer mensaje cuyo coste acumulado desde el
# principio del historial alcanza k·B», con B = TRIM_BLOCK_FRACTION de la ventana que se concede al historial (% sobre el num_ctx
# medido, sin tamaños fijos). Se elige el primer corte que cabe: entre dos cortes el prefijo es idéntico (el recorte solo se
# mueve cuando el historial crece B tokens) y cada salto libera ≈ B (≈30 % de la ventana del historial).
TRIM_BLOCK_FRACTION = 0.30
# R1 tuning (4-dic): con ventanas pequeñas (≤ 8 k) el historial disponible es corto y cada salto de 30 % ocurre casi cada turno;
# se recorta en saltos de 50 % (menos rupturas del prefijo KV; pierde antes más historial, que el resumen amortizado recoge).
TRIM_BLOCK_FRACTION_SMALL = 0.50
SMALL_CTX = 8192


def block_fraction_for(num_ctx: int | None) -> float:
    """Fracción de bloque del recorte según la ventana medida (R1 tuning)."""
    return TRIM_BLOCK_FRACTION_SMALL if num_ctx and int(num_ctx) <= SMALL_CTX else TRIM_BLOCK_FRACTION


def trim_history(messages: list[dict], max_tokens: int, est: Estimator, *, block_fraction: float | None = None) -> list[dict]:
    """Quita lo más antiguo primero, POR BLOQUES; siempre conserva el último mensaje de usuario y lo posterior.

    `block_fraction=0` devuelve el comportamiento clásico (un mensaje cada vez, el máximo que cabe).

    AUD-CTX-07: en los modos `structured`/`text` los resultados de herramientas viajan como mensajes de USUARIO
    («Resultados de las herramientas:…»). Antes el «último mensaje de usuario» era ese bloque y la PETICIÓN real del usuario,
    anterior, se descartaba: el modelo seguía trabajando sin saber qué se le había pedido. Ahora la última petición real se
    conserva siempre (fijada delante de lo que quede) y lo que se descarta son las rondas antiguas intermedias."""
    block_fraction = TRIM_BLOCK_FRACTION if block_fraction is None else block_fraction
    costs = [est(str(m.get("content", ""))) + 4 for m in messages]

    def es_resultado(m):
        return str(m.get("content", "")).startswith("Resultados de las herramientas:")
    ult_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=0)
    real = max((i for i, m in enumerate(messages) if m.get("role") == "user" and not es_resultado(m)), default=None)
    fijo = [messages[real]] if real is not None and real < ult_user else []
    fijo_cost = costs[real] if fijo else 0
    suffix = [0] * (len(messages) + 1)                      # suffix[k] = coste de messages[k:]
    for i in range(len(messages) - 1, -1, -1):
        suffix[i] = suffix[i + 1] + costs[i]

    def cost_from(k):
        return suffix[k] + (0 if not fijo or k <= real else fijo_cost)
    block = int(max_tokens * block_fraction) if block_fraction and max_tokens > 0 else 0
    keep_from, acumulado, siguiente = 0, 0, block
    while keep_from < ult_user and cost_from(keep_from) > max_tokens:
        if block:
            # siguiente corte de la rejilla: primer índice cuyo coste acumulado desde el principio alcanza k·B (k creciente)
            while keep_from < ult_user:
                acumulado += costs[keep_from]
                keep_from += 1
                if acumulado >= siguiente:
                    siguiente = (acumulado // block + 1) * block
                    break
        else:
            keep_from += 1
    # no dejar un resultado de herramienta huérfano al principio
    while keep_from < ult_user and messages[keep_from].get("role") == "tool":
        keep_from += 1
    # N2: el historial recortado no empieza con un mensaje de assistant (ni con un par herramienta incompleto): se avanza hasta el
    # primer mensaje de usuario (los resultados de herramientas que cuelgan de ese assistant se saltan con él).
    if keep_from > 0 and (not fijo or keep_from <= real):
        k = keep_from
        while k < ult_user and messages[k].get("role") in ("assistant", "tool"):
            k += 1
        if messages[k].get("role") == "user" or k >= ult_user:
            keep_from = k
    return ([] if not fijo or keep_from <= real else fijo) + messages[keep_from:]


def prefix_hash(stable: dict[str, str]) -> str:
    """Huella de las capas ①–⑤: si cambia, Ollama no podrá reutilizar la caché de prompt."""
    return hashlib.sha256(json.dumps([stable.get(n, "") for n in STABLE_LAYERS], ensure_ascii=False).encode()).hexdigest()[:16]


@dataclass
class LayerReport:
    name: str
    tokens_before: int
    tokens_after: int
    cap: int | None
    trimmed: bool = False
    over_budget: bool = False


@dataclass
class FitReport:
    num_ctx: int
    layers: list[LayerReport] = field(default_factory=list)
    used: int = 0
    reserve: int = 0
    warnings: list[str] = field(default_factory=list)

    @property
    def free(self) -> int:
        return self.num_ctx - self.used - self.reserve

    def as_dict(self) -> dict:
        return {"num_ctx": self.num_ctx, "used": self.used, "reserve": self.reserve, "free": self.free,
                "layers": [vars(r) for r in self.layers], "warnings": self.warnings}


class ContextAssembler:
    """Reúne las capas en orden fijo, aplica el presupuesto y devuelve (mensajes, informe)."""

    def __init__(self, num_ctx: int, est: Estimator, *, reserve: float = RESERVE_FRACTION):
        if not (RESERVE_MIN <= reserve <= RESERVE_MAX):
            raise LayerError(f"la reserva de respuesta debe estar entre {RESERVE_MIN:.0%} y {RESERVE_MAX:.0%}")
        self.num_ctx, self.est, self.reserve = int(num_ctx), est, reserve
        self.text: dict[str, str] = {}
        self.tools: list[dict] = []
        self.history: list[dict] = []
        self.turn: str = ""
        self.retrieved: str = ""
        self.pinned: set[str] = set()          # N1: capas que no se recortan por el exceso del grupo (p. ej. el system[0] estable)

    # ── entrada ─────────────────────────────────────────────────────────────
    def set(self, layer: str, text: str, *, volatile: bool = False) -> None:
        if layer not in LAYER_ORDER or layer in ("tools", "history", "turn"):
            raise LayerError(f"capa de texto desconocida: {layer}")
        if volatile and layer in STABLE_LAYERS:
            raise LayerError(f"la capa «{layer}» es estable (①–⑤): no admite datos volátiles; ponlos en el turno")
        self.text[layer] = text or ""

    def set_tools(self, schemas: list[dict]) -> None:
        self.tools = list(schemas)

    def set_history(self, messages: list[dict]) -> None:
        self.history = list(messages)

    def set_turn(self, prompt: str, retrieved: str = "") -> None:
        self.turn, self.retrieved = prompt, retrieved

    # ── ajuste ──────────────────────────────────────────────────────────────
    def _tokens(self, s: str) -> int:
        return self.est(s)

    def fit(self) -> tuple[list[dict], list[dict], FitReport]:
        """Devuelve (mensajes, esquemas de herramientas, informe)."""
        rep = FitReport(self.num_ctx, reserve=int(self.num_ctx * self.reserve))
        tools_json = json.dumps(self.tools, ensure_ascii=False) if self.tools else ""
        texts = dict(self.text)
        texts["retrieved"] = self.retrieved
        caps: dict[str, int] = {}
        for _grupo, (capas, frac) in BUDGET.items():
            tope = int(self.num_ctx * frac)
            for c in capas:
                caps[c] = tope
            # las capas de un grupo comparten tope: se recorta de la última a la primera
            total = sum(self._tokens(tools_json) if c == "tools" else self._tokens(texts.get(c, "")) for c in capas)
            if total > tope:
                exceso = total - tope
                for c in reversed(capas):
                    if c == "tools" or c in self.pinned:
                        continue                                   # los esquemas no se cortan a medias; las fijadas se recortan fuera
                    t = texts.get(c, "")
                    antes = self._tokens(t)
                    if antes and exceso > 0:
                        nuevo = trim_text(t, max(0, antes - exceso), self.est)
                        texts[c] = nuevo
                        exceso -= antes - self._tokens(nuevo)
        for c in ("system", "tools", "instructions", "memory_index", "skills", "symbol_map"):
            before = self._tokens(tools_json) if c == "tools" else self._tokens(self.text.get(c, ""))
            after = before if c == "tools" else self._tokens(texts.get(c, ""))
            grupo_cap = caps.get(c)
            over = c == "tools" and grupo_cap is not None and before > grupo_cap
            rep.layers.append(LayerReport(c, before, after, grupo_cap, trimmed=after < before, over_budget=over))
            if over:
                rep.warnings.append(f"Los esquemas de herramientas ocupan {before} tokens (tope {grupo_cap}): "
                                    "expón menos herramientas (perfil de tarea).")
        # recuperado
        antes_r = self._tokens(self.retrieved)
        rep.layers.append(LayerReport("retrieved", antes_r, self._tokens(texts["retrieved"]), caps.get("retrieved"),
                                      trimmed=self._tokens(texts["retrieved"]) < antes_r))
        # historial: lo que queda tras sistema/instrucciones/proyecto/recuperado/turno y la reserva
        fijo = sum(r.tokens_after for r in rep.layers) + self._tokens(self.turn) + rep.reserve
        hist_cap = max(0, self.num_ctx - fijo)
        hist_before = sum(self._tokens(str(m.get("content", ""))) + 4 for m in self.history)
        hist = trim_history(self.history, hist_cap, self.est, block_fraction=block_fraction_for(self.num_ctx)) if hist_before > hist_cap else list(self.history)
        hist_after = sum(self._tokens(str(m.get("content", ""))) + 4 for m in hist)
        rep.layers.append(LayerReport("history", hist_before, hist_after, hist_cap, trimmed=len(hist) < len(self.history)))
        rep.layers.append(LayerReport("turn", self._tokens(self.turn), self._tokens(self.turn), None))
        rep.used = sum(r.tokens_after for r in rep.layers)
        if rep.used + rep.reserve > self.num_ctx:
            rep.warnings.append("Aun recortando, el contexto no cabe con la reserva de respuesta: sube num_ctx o reduce capas.")
        # mensajes en el orden fijo
        msgs: list[dict] = []
        for c in ("system", "instructions", "memory_index", "skills", "symbol_map"):
            if texts.get(c):
                msgs.append({"role": "system", "content": texts[c]})
        msgs += hist
        turno = self.turn if not texts["retrieved"] else f"{texts['retrieved']}\n\n{self.turn}"
        if turno:
            msgs.append({"role": "user", "content": turno})
        from app.security.credentials import scrub_messages
        return scrub_messages(msgs), self.tools, rep

    def stable_prefix_hash(self) -> str:
        return prefix_hash({**self.text, "tools": json.dumps(self.tools, ensure_ascii=False)})
