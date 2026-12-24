"""engine.py (importable como app.core.context_engine): contexto que solo crece por el final (E14).

El motor reutiliza lo que ya leyó mientras el principio del prompt sea idéntico. En el diagnóstico del 23-dic el 41 % del tiempo del
modelo se fue en releer contexto ya leído, porque cada paso cambiaba algo que no era el final. Cuatro piezas:

  · `stable_prefix_builder` / `ToolOrder`: mismas herramientas, mismo orden y mismos bytes mientras dure la conversación.
  · `FrozenEstimator`: la medida con la que se recorta no se mueve a mitad de tarea (los puntos de corte tampoco).
  · `TaskRecitation`: el plan y el estado se AÑADEN al final cuando cambian; no se pegan y se despegan en cada petición.
    En tareas largas mantiene `task_plan.md` y `findings.md`.
  · `reversible_offload`: una salida de más de 4 KB queda entera en `.andromeda/scratch/<turno>/` y en el contexto entra un extracto
    con su id. Escribe y lee por `mcp/spill` (mismos permisos, misma purga, sin secretos).

Nada de esto concede permisos ni usa el modelo. En incógnito no se escribe ningún archivo.
"""
from __future__ import annotations

import hashlib
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from app.context.compact import find_artifact_id, is_error

OFFLOAD_BYTES = 4096                  # E14: por encima, la salida va a disco
LONG_TASK_STEPS = 8                   # E14: a partir de aquí la tarea es larga
RECITE_EVERY = 8                      # pasos sin repetir el estado antes de volver a ponerlo al final
MAX_CONVERSATIONS = 200
DOCUMENT_CATEGORIES = frozenset({"web", "documents"})
# Su texto ya está en disco o es justo lo que se pidió leer: volcarlo obligaría a leerlo dos veces.
KEEP_INLINE = frozenset({"read_file", "read_symbol", "esquema_archivo", "read_tool_result", "use_skill", "find_skills", "skill_resource",
                         "find_tools", "explore", "subagent_run", "update_plan", "context_stats"})
KEEP_INLINE_PREFIXES = ("memory_", "artifact_")


# ── prefijo estable ─────────────────────────────────────────────────────────
def stable_json(obj) -> str:
    """Los mismos datos dan siempre los mismos bytes, vengan las claves en el orden que vengan."""
    from app.providers.prefix_telemetry import canonical_json
    return canonical_json(obj)


def _tool_name(schema: dict) -> str:
    return str((schema.get("function") or {}).get("name") or schema.get("name") or "")


@dataclass(frozen=True)
class StablePrefix:
    system: str
    tools: list[dict]
    text: str
    fingerprint: str


def stable_prefix_builder(system: str, tools: list[dict], previous: list[str] | None = None) -> StablePrefix:
    """Prefijo (sistema + herramientas) determinista. `previous` = orden ya enviado: lo conocido no se mueve y lo nuevo va detrás."""
    if previous:
        lugar = {n: i for i, n in enumerate(previous)}
        tools = sorted(tools, key=lambda t: lugar.get(_tool_name(t), len(lugar)))
    text = f"{(system or '').strip()}\n{stable_json(tools)}"
    return StablePrefix(system, list(tools), text, hashlib.sha256(text.encode("utf-8")).hexdigest()[:16])


class ToolOrder:
    """Orden de herramientas ya enviado en cada conversación. Reordenarlas según el último mensaje obliga a releerlo todo."""

    def __init__(self):
        self._orders: OrderedDict[str, list[str]] = OrderedDict()
        self._levels: dict[str, int] = {}
        self._lock = threading.Lock()

    def apply(self, key: str | None, tools: list[dict]) -> list[dict]:
        if not key:
            return tools
        with self._lock:
            previous = self._orders.get(key, [])
            out = stable_prefix_builder("", tools, previous).tools
            vistos = set(previous)
            self._orders[key] = [*previous, *(n for n in map(_tool_name, out) if n not in vistos)]
            self._orders.move_to_end(key)
            while len(self._orders) > MAX_CONVERSATIONS:
                self._levels.pop(self._orders.popitem(last=False)[0], None)
        return out

    def level(self, key: str) -> int:
        """0 completo, 1 compacto, 2 diferido. Solo sube."""
        with self._lock:
            return self._levels.get(key, 0)

    def set_level(self, key: str, level: int) -> None:
        with self._lock:
            self._levels[key] = max(level, self._levels.get(key, 0))

    def forget(self, key: str) -> None:
        with self._lock:
            self._orders.pop(key, None)
            self._levels.pop(key, None)


TOOL_ORDER = ToolOrder()


class FrozenEstimator:
    """Estimador con la calibración del principio de la tarea. El medidor real sigue aprendiendo; aquí solo se relee con `refresh()`,
    cuando el prefijo ya se ha roto por otro motivo (limpieza o resumen)."""

    def __init__(self, meter):
        self.meter = meter
        self._ratios: dict[str, float] = {}

    def refresh(self) -> None:
        self._ratios.clear()

    def __call__(self, text: str) -> int:
        medir = getattr(self.meter, "chars_per_token", None)
        if medir is None:
            return self.meter.estimate(text)
        if not text:
            return 0
        from app.context.meter import detect_lang
        lang = detect_lang(text)
        if lang not in self._ratios:
            self._ratios[lang] = medir(lang)
        return max(1, round(len(text) / self._ratios[lang]))


# ── recitado de la tarea ────────────────────────────────────────────────────
def _line(value, cap: int = 80) -> str:
    return re.sub(r"[\x00-\x1f\x7f`]+", " ", str(value or "")).strip()[:cap]


@dataclass
class TaskRecitation:
    """Notas de estado al final del prompt. `sync` añade una nota solo si cambió o si la última quedó lejos."""
    goal: str = ""
    root: Path | str | None = None
    turn_id: str = ""
    write_files: bool = True
    _last: dict[str, str] = field(default_factory=dict)
    _step: dict[str, int] = field(default_factory=dict)
    _plan: str = ""
    _written: dict[str, str] = field(default_factory=dict)

    @staticmethod
    def _find(messages: list[dict], text: str) -> int | None:
        return next((i for i in range(len(messages) - 1, -1, -1)
                     if messages[i].get("role") == "system" and messages[i].get("content") == text), None)

    def sync(self, messages: list[dict], *, plan: str = "", note: str = "", step: int = 0) -> list[str]:
        """Añade al final de `messages` lo que falte. Devuelve los textos añadidos."""
        added = []
        larga = step > LONG_TASK_STEPS
        if larga:
            self.save(messages, plan, step)
        vencido = step - self._step.get("plan", 0) >= RECITE_EVERY
        cambio = plan != self._plan
        anterior = self._last.get("plan", "")
        if plan or (larga and self.goal):
            if cambio or not anterior or (larga and vencido) or self._find(messages, anterior) is None:
                added.append(self._put(messages, "plan", self.render(messages, plan, step) if larga else plan, step))
        elif self._plan:
            added.append(self._put(messages, "plan", "El plan anterior ya no está vigente.", step))
        self._plan = plan
        previa = self._last.get("note", "")
        if note:
            if note != previa or self._find(messages, note) is None:
                added.append(self._put(messages, "note", note, step))
        elif previa:
            messages.append({"role": "system", "content": "La indicación de fase anterior ya no se aplica. Sigue con la tarea."})
            added.append(messages[-1]["content"])
            self._last.pop("note")
        return added

    def _put(self, messages: list[dict], kind: str, text: str, step: int) -> str:
        messages.append({"role": "system", "content": text})
        self._last[kind], self._step[kind] = text, step
        self._seen.add(text)
        return text

    def __post_init__(self):
        self._seen: set[str] = set()

    def prune(self, messages: list[dict]) -> list[dict]:
        """Quita las notas superadas. Solo cuando el prefijo ya se rompió por otro motivo: quitarlas antes obligaría a releer."""
        vigentes = {self._find(messages, t) for t in self._last.values()}
        return [m for i, m in enumerate(messages)
                if i in vigentes or m.get("role") != "system" or m.get("content") not in self._seen]

    def _facts(self, messages: list[dict]) -> dict:
        from app.context.facts import extract_facts
        return extract_facts(messages)

    def render(self, messages: list[dict], plan: str, step: int) -> str:
        """Estado breve. Del trabajo hecho solo rutas y nombres de herramienta: el texto de un error puede venir de fuera y aquí
        tendría rango de sistema (el texto íntegro sigue en su mensaje y en findings.md)."""
        f = self._facts(messages)
        lines = [plan] if plan else []
        lines.append(f"Estado en el paso {step}:")
        if self.goal:
            lines.append(f"- Petición: {_line(self.goal, 240)}")
        if f["written"]:
            lines.append("- Archivos modificados: " + ", ".join(_line(p) for p in f["written"]))
        fallos = list(dict.fromkeys(_line(e.split(" → ")[0], 40) for e in f["errors"]))
        if fallos:
            lines.append("- Con errores en esta tarea: " + ", ".join(fallos))
        return "\n".join(lines)

    def save(self, messages: list[dict], plan: str, step: int) -> None:
        """`task_plan.md` y `findings.md` al día. Sin carpeta o en incógnito no se escribe nada; un fallo de disco no para la tarea."""
        if not self.write_files or not self.root or not self.turn_id:
            return
        from app.context.facts import render_facts
        docs = {"task_plan.md": f"# Plan de la tarea\n\nPetición: {_line(self.goal, 600)}\n\n{plan or 'Sin plan declarado.'}\n",
                "findings.md": f"# Hallazgos\n\n{render_facts(self._facts(messages)) or 'Todavía no hay hallazgos.'}\n"}
        from app.mcp.spill import write_scratch
        for name, text in docs.items():
            if self._written.get(name) != text and write_scratch(name, text, self.turn_id, self.root):
                self._written[name] = text


# ── volcado reversible ──────────────────────────────────────────────────────
@dataclass(frozen=True)
class Offload:
    text: str                         # lo que entra en el contexto
    artifact_id: str | None = None    # None: no se volcó y `text` es el original
    path: str | None = None


def offload_enabled() -> bool:
    return os.environ.get("ANDROMEDA_OFFLOAD", "").strip().lower() not in ("0", "false", "no", "off")


def keeps_inline(tool: str) -> bool:
    return tool in KEEP_INLINE or str(tool).startswith(KEEP_INLINE_PREFIXES)


def excerpt_bytes(category: str = "", num_ctx: int | None = None) -> int:
    """Tamaño del extracto. Una página o un documento se piden para leerlos: su extracto crece con la ventana medida."""
    if category not in DOCUMENT_CATEGORIES or not num_ctx:
        return OFFLOAD_BYTES
    from app.mcp.spill import limit_tokens_for
    return max(OFFLOAD_BYTES, limit_tokens_for("", num_ctx) * 3)


_CLIPPED = re.compile(r'\[recortado: .*?read_tool_result\(id="([^"]+)"', re.S)


def clipped_original(text: str, extra: dict) -> tuple[str, tuple[str, str] | None] | None:
    """Si el resultado llegó recortado, su texto completo (aún en memoria) y dónde quedó guardado."""
    m = _CLIPPED.search(text[-900:])
    full = (extra.get("result_archive") or {}).get(m.group(1)) if m else None
    if full is None:
        return None
    aid = (extra.get("result_artifacts") or {}).get(m.group(1))
    path = (extra.get("result_paths") or {}).get(aid)
    return full, (aid, path) if path else None


def _cut(text: str, size: int, *, tail: bool = False) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= size:
        return text
    return (raw[-size:] if tail else raw[:size]).decode("utf-8", errors="ignore")


def reversible_offload(text: str, tool: str, turn_id: str, root: Path | str | None, *, external: bool = False,
                       limit: int = OFFLOAD_BYTES, excerpt: int = OFFLOAD_BYTES, reader: str = "read_tool_result",
                       stored: tuple[str, str] | None = None) -> Offload:
    """Guarda `text` si pasa de `limit` bytes y devuelve un extracto con el id para recuperarlo. Los errores no se tocan: el modelo
    necesita la traza entera para no repetirlos. Sin disco devuelve el original. `stored` = (id, ruta) si `text` ya se guardó."""
    if not text or len(text.encode("utf-8")) <= max(limit, excerpt) or is_error(text) or keeps_inline(tool) or not root:
        return Offload(text)
    if stored is None and find_artifact_id(text):                    # ya tiene copia recuperable (salida recortada antes)
        return Offload(text)
    from app.mcp.spill import relevant_fields, store_artifact
    from app.security.redact import redact_secrets
    body = redact_secrets(text)[0]
    got = stored or store_artifact(body, tool, root=root, turn=turn_id, external=external)
    if got is None:
        return Offload(text)
    aid, path = got
    como = f'read_tool_result(id="{aid}", offset, limit)' if reader == "read_tool_result" else f'read_file(path="{path}", offset, limit)'
    cabecera = (f"[Salida de {_line(tool, 40)}: {len(body)} caracteres, {body.count(chr(10)) + 1} líneas. Aquí va un extracto; "
                f"completa en {path}, por partes con {como}.]")
    campos = relevant_fields(body, 300)
    libre = max(600, excerpt - len(cabecera.encode()) - len(campos.encode()) - (420 if external else 120))
    inicio = _cut(body, libre * 2 // 3)
    final = _cut(body, libre // 3, tail=True)
    omitido = len(body) - len(inicio) - len(final)
    extracto = (f"Líneas clave: {campos}\n" if campos else "") + f"{inicio}\n[… {omitido} caracteres …]\n{final}"
    if external:
        from app.security.external_content import wrap_external
        extracto = wrap_external(extracto, tool)
    return Offload(f"{cabecera}\n{extracto}", aid, path)
