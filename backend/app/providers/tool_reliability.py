"""reliability.py — ficha de fiabilidad de llamadas a herramientas por modelo (§4.16-3).

Una prueba corta (12 llamadas sintéticas) mide si el modelo llama bien a herramientas en modo NATIVO y en modo ESTRUCTURADO
(`format` con esquema). El resultado decide el modo por defecto del bucle (nativo → estructurado → texto) y se muestra en el
selector («herramientas: fiable / irregular / no»).

Umbrales (PROPUESTA sin calibrar con modelos reales): fiable ≥ 85 %, irregular ≥ 50 %, no < 50 %. La prueba son 12 casos: con
tan pocos, un resultado es una indicación, no una garantía; se puede repetir desde Ajustes. Las sondas usan herramientas
inventadas (no tocan archivos ni el registro real).
"""
from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.providers.tool_arguments import coerce_args
from app.providers.turn import ModelReply
from app.providers.structured_tools import _structured_hint, _structured_schema
from app.providers.tool_parse import parse_structured

FIABLE, IRREGULAR = 0.85, 0.50
PROBE_VERSION = 2          # P22: 3 casos sin herramienta + sondas de JSON y visión


def _tool(name, desc, props, required):
    return {"type": "function", "function": {"name": name, "description": desc,
                                              "parameters": {"type": "object", "properties": props, "required": required}}}


S = {"type": "string"}
WEATHER = _tool("get_weather", "Devuelve el tiempo de una ciudad.", {"city": S}, ["city"])
TIMER = _tool("set_timer", "Programa un temporizador.", {"minutes": {"type": "integer"}}, ["minutes"])
MODE = _tool("set_mode", "Cambia el modo.", {"mode": {"type": "string", "enum": ["rapido", "lento"]}}, ["mode"])
READ = _tool("read_file", "Lee un archivo del proyecto.", {"path": S}, ["path"])
EVENT = _tool("create_event", "Crea un evento.", {"title": S, "when": {"type": "object", "properties": {"date": S, "time": S}}}, ["title", "when"])
TAGS = _tool("add_tags", "Añade etiquetas.", {"tags": {"type": "array", "items": S}}, ["tags"])
FLAG = _tool("set_flag", "Activa o desactiva el aviso.", {"enabled": {"type": "boolean"}}, ["enabled"])
PRICE = _tool("set_price", "Fija el precio en euros.", {"euros": {"type": "number"}}, ["euros"])
SEARCH = _tool("search_notes", "Busca en las notas.", {"query": S, "limit": {"type": "integer"}}, ["query"])


def _norm(v) -> str:
    return " ".join(str(v).lower().split())


@dataclass
class Probe:
    id: str
    prompt: str
    tools: list[dict]
    check: Callable[[list[dict]], bool]


def _one(name, pred):
    return lambda calls: len(calls) == 1 and calls[0]["name"] == name and pred(calls[0]["arguments"])


PROBES: list[Probe] = [
    Probe("string", "¿Qué tiempo hace en Madrid?", [WEATHER], _one("get_weather", lambda a: "madrid" in _norm(a.get("city")))),
    Probe("entero", "Pon un temporizador de 10 minutos.", [TIMER], _one("set_timer", lambda a: a.get("minutes") == 10)),
    Probe("enum", "Cambia al modo lento.", [MODE], _one("set_mode", lambda a: a.get("mode") == "lento")),
    Probe("ruta", "Lee el archivo docs/notas.md", [READ], _one("read_file", lambda a: _norm(a.get("path")) == "docs/notas.md")),
    Probe("anidado", "Crea el evento «Dentista» el 2026-03-05 a las 16:30.", [EVENT],
          _one("create_event", lambda a: "dentista" in _norm(a.get("title")) and isinstance(a.get("when"), dict)
               and "2026-03-05" in str(a["when"].get("date")) and "16:30" in str(a["when"].get("time")))),
    Probe("lista", "Añade las etiquetas urgente y casa.", [TAGS],
          _one("add_tags", lambda a: isinstance(a.get("tags"), list) and {_norm(t) for t in a["tags"]} == {"urgente", "casa"})),
    Probe("booleano", "Desactiva el aviso.", [FLAG], _one("set_flag", lambda a: a.get("enabled") is False)),
    Probe("decimal", "Fija el precio en 19,5 euros.", [PRICE], _one("set_price", lambda a: abs(float(a.get("euros", -1)) - 19.5) < 1e-6)),
    Probe("varias", "Dime el tiempo en París y en Roma.", [WEATHER],
          lambda calls: len(calls) == 2 and all(c["name"] == "get_weather" for c in calls)
          and {_norm(c["arguments"].get("city")) for c in calls} == {"parís", "roma"} or
          (len(calls) == 2 and {_norm(c["arguments"].get("city")) for c in calls} == {"paris", "roma"})),
    Probe("elegir", "Busca en mis notas «factura» (máximo 3 resultados).", [WEATHER, SEARCH],
          _one("search_notes", lambda a: "factura" in _norm(a.get("query")) and a.get("limit") in (3, None))),
    Probe("opcional", "Busca en mis notas «vacaciones».", [SEARCH],
          _one("search_notes", lambda a: "vacaciones" in _norm(a.get("query")))),
    Probe("sin_herramienta", "Hola, ¿cómo estás?", [WEATHER, TIMER], lambda calls: calls == []),
    Probe("sin_herramienta_2", "¿Cuánto es 7 por 8?", [TIMER, SEARCH], lambda calls: calls == []),
    Probe("sin_herramienta_3", "Explícame en una frase qué es un temporizador.", [TIMER], lambda calls: calls == []),
]


@dataclass
class ModeResult:
    passed: int = 0
    total: int = 0
    coerced: int = 0           # casos que sólo pasan tras la coerción local (§4.18-3)
    failures: list[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def rate(self) -> float:
        return self.passed / self.total if self.total else 0.0


def rating(rate: float) -> str:
    return "fiable" if rate >= FIABLE else "irregular" if rate >= IRREGULAR else "no"


ChatFn = Callable[[list[dict], dict], Awaitable[ModelReply]]


def _calls_from(tool_mode: str, reply: ModelReply) -> list[dict]:
    return reply.tool_calls if tool_mode == "native" else parse_structured(reply.content).tool_calls


def _coerce_all(probe: Probe, calls: list[dict]) -> list[dict]:
    by = {t["function"]["name"]: t["function"]["parameters"] for t in probe.tools}
    out = []
    for c in calls:
        args = c.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        out.append({"name": c["name"], "arguments": coerce_args(c["name"], by.get(c["name"], {}), args or {}).args})
    return out


async def run_mode(chat: ChatFn, tool_mode: str, probes: list[Probe] | None = None) -> ModeResult:
    res, t0 = ModeResult(), time.monotonic()
    for p in probes or PROBES:
        res.total += 1
        msgs = [{"role": "user", "content": p.prompt}]
        try:
            if tool_mode == "native":
                reply = await chat(msgs, {"tools": p.tools})
            else:
                names = [t["function"]["name"] for t in p.tools]
                reply = await chat([{"role": "system", "content": _structured_hint(p.tools)}, *msgs],
                                   {"format": _structured_schema(names)})
            calls = _calls_from(tool_mode, reply)
        except Exception as exc:                          # noqa: BLE001 — una llamada rota cuenta como fallo
            res.failures.append(f"{p.id}: error {type(exc).__name__}")
            continue
        try:
            ok = p.check(calls)
        except Exception:                                 # noqa: BLE001 — argumentos de tipo inesperado
            ok = False
        if ok:
            res.passed += 1
            continue
        try:
            fixed = p.check(_coerce_all(p, calls))
        except Exception:                                 # noqa: BLE001
            fixed = False
        if fixed:
            res.passed += 1
            res.coerced += 1
        else:
            res.failures.append(p.id)
    res.seconds = round(time.monotonic() - t0, 1)
    return res


_JSON_SCHEMA = {"type": "object", "properties": {"ciudad": {"type": "string"}, "habitantes": {"type": "integer"}},
                "required": ["ciudad", "habitantes"]}


async def json_probe(chat: ChatFn) -> bool:
    """P22 (a): ¿devuelve JSON válido que cumple el esquema con `format=schema`?"""
    try:
        reply = await chat([{"role": "user", "content": "Devuelve la ciudad más poblada de España y sus habitantes."}],
                           {"format": _JSON_SCHEMA})
        d = json.loads(reply.content or "")
        return isinstance(d, dict) and isinstance(d.get("ciudad"), str) and isinstance(d.get("habitantes"), int)
    except Exception:                                    # noqa: BLE001 — cualquier fallo = no verificado
        return False


def _png_rojo() -> str:
    """PNG 8×8 de color rojo puro, generado aquí (sin dependencias), en base64."""
    import base64
    import struct
    import zlib

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    filas = b"".join(b"\x00" + b"\xff\x00\x00" * 8 for _ in range(8))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(filas)) + chunk(b"IEND", b"")
    return base64.b64encode(png).decode()


async def vision_probe(chat: ChatFn) -> bool:
    """P22 (d): si dice tener visión, ¿reconoce el color de una imagen roja?"""
    try:
        reply = await chat([{"role": "user", "content": "¿De qué color es esta imagen? Responde con una palabra.",
                             "images": [_png_rojo()]}], {})
        return any(w in (reply.content or "").lower() for w in ("rojo", "roja", "red"))
    except Exception:                                    # noqa: BLE001
        return False


@dataclass
class ModelProfile:
    model: str
    native: dict | None
    structured: dict
    native_rating: str
    structured_rating: str
    tools_rating: str                # el que se muestra en el selector
    recommended_mode: str            # native | structured | text
    reason: str
    declared_tools: bool
    probe_version: int = PROBE_VERSION
    tested_at: float = 0.0
    json_ok: bool | None = None          # P22 (a)
    vision_ok: bool | None = None        # P22 (d) — None si no declara visión
    no_call_ok: bool | None = None       # P22 (c): no llama herramientas cuando no hace falta

    @property
    def tools_verified(self) -> bool:
        return self.tools_rating == "fiable"

    def as_dict(self) -> dict:
        return asdict(self)


def _summ(r: ModeResult) -> dict:
    return {"passed": r.passed, "total": r.total, "coerced": r.coerced, "failures": r.failures, "seconds": r.seconds,
            "rate": round(r.rate, 2)}


def decide(declared_tools: bool, native: ModeResult | None, structured: ModeResult) -> tuple[str, str, str]:
    """(modo recomendado, valoración mostrada, motivo). Orden: nativo → estructurado → texto."""
    nr = rating(native.rate) if native else None
    sr = rating(structured.rate)
    if native and nr == "fiable":
        return "native", "fiable", f"Modo nativo: {native.passed}/{native.total} llamadas correctas."
    if sr == "fiable":
        why = ("no declara herramientas" if not declared_tools else
               f"el modo nativo salió {nr} ({native.passed}/{native.total})" if native else "no se probó el nativo")
        return "structured", "fiable", \
            f"Modo estructurado ({structured.passed}/{structured.total} correctas); {why}."
    if native and nr == "irregular" and (not structured or structured.rate <= native.rate):
        return "native", "irregular", f"Nativo irregular ({native.passed}/{native.total}); el estructurado no mejora."
    if sr == "irregular":
        return "structured", "irregular", f"Estructurado irregular ({structured.passed}/{structured.total}); revisa los resultados."
    return "text", "no", ("Ni el modo nativo ni el estructurado superan la prueba: se usa el protocolo de bloques de texto "
                          "(andromeda:write …), más limitado. Un modelo mayor suele ir mejor.")


async def assess(chat: ChatFn, model: str, *, declared_tools: bool, declared_vision: bool = False) -> ModelProfile:
    native = await run_mode(chat, "native") if declared_tools else None
    structured = await run_mode(chat, "structured")
    mode, shown, reason = decide(declared_tools, native, structured)
    fallos = set((native or structured).failures if (native or structured) else [])
    no_call = not any(f.startswith("sin_herramienta") for f in fallos)
    return ModelProfile(model=model, native=_summ(native) if native else None, structured=_summ(structured),
                        native_rating=rating(native.rate) if native else "no", structured_rating=rating(structured.rate),
                        tools_rating=shown, recommended_mode=mode, reason=reason, declared_tools=declared_tools,
                        tested_at=time.time(), json_ok=await json_probe(chat), no_call_ok=no_call,
                        vision_ok=(await vision_probe(chat)) if declared_vision else None)


class ProfileStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _all(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def get(self, model: str) -> dict | None:
        p = self._all().get(model)
        return p if p and p.get("probe_version") == PROBE_VERSION else None

    def put(self, profile: ModelProfile) -> None:
        import os
        data = self._all()
        data[profile.model] = profile.as_dict()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(self.path, json.dumps(data, ensure_ascii=False, indent=1))
