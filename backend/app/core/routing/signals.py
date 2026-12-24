"""signals.py — motor de señales (P34). Cada señal: async (request, state) -> Signal. Se evalúan en paralelo con un
tope TOTAL de 150 ms: la que no llega a tiempo queda ausente. Determinista y sin red."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

TIMEOUT_S = 0.150


@dataclass
class Signal:
    name: str
    value: object
    confidence: float = 1.0


# P35.2: intención explícita en es/en/fr/de/zh
_INTENT = [
    ("min_level", "high", re.compile(r"piensa (a fondo|bien|despacio|con calma)|think (hard|carefully|deeply)|réfléchis bien|"
                                     r"denk (gründlich|genau) nach|仔细想|深入思考", re.I)),
    ("max_level", "mid", re.compile(r"\b(rápido|rapido|brevemente|en una (línea|frase)|quick(ly)?|briefly|in one line|"
                                    r"vite|rapidement|kurz|schnell)\b|简短|快速", re.I)),
    ("force_local", True, re.compile(r"en privado|sin internet|sin red|privately|offline|no internet|en privé|sans internet|"
                                     r"privat|ohne internet|离线|不要联网", re.I)),
]
_PII = [("dni", re.compile(r"\b\d{8}[A-HJ-NP-TV-Z]\b")), ("nie", re.compile(r"\b[XYZ]\d{7}[A-Z]\b")),
        ("iban", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}\b")),
        ("tarjeta", re.compile(r"\b(?:\d[ -]?){13,16}\b")), ("email", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")),
        ("telefono", re.compile(r"(?:\+34\s?)?\b[6-9]\d{2}\s?\d{3}\s?\d{3}\b"))]


def parse_intent(text: str) -> dict:
    out = {}
    for key, val, pat in _INTENT:
        if pat.search(text or ""):
            out[key] = val
    return out


async def complexity(req: dict, state: dict) -> Signal:
    from app.core.linear_orchestrator import _complexity_score
    return Signal("complexity", _complexity_score(req.get("prompt", "")))


async def modality(req: dict, state: dict) -> Signal:
    return Signal("modality", "vision" if req.get("images") else ("audio" if req.get("audio") else "text"))


async def explicit_intent(req: dict, state: dict) -> Signal:
    return Signal("explicit_intent", parse_intent(req.get("prompt", "")))


async def risk(req: dict, state: dict) -> Signal:
    texto = req.get("prompt", "") + "\n" + "\n".join(req.get("external", []) or [])
    pii = [n for n, p in _PII if p.search(texto)]
    from app.security.pi_probe import scan
    iny = scan("\n".join(req.get("external", []) or []))
    return Signal("risk", {"pii": min(1.0, 0.5 * len(pii)) if pii else 0.0, "pii_kinds": pii, "injection": bool(iny)})


async def preference(req: dict, state: dict) -> Signal:
    return Signal("preference", state.get("last_override"))


async def system_state(req: dict, state: dict) -> Signal:
    return Signal("system_state", {"loaded": state.get("loaded_model"), "vram_free_gb": state.get("vram_free_gb"),
                                   "battery": state.get("battery")})


DEFAULT = (complexity, modality, explicit_intent, risk, preference, system_state)


async def evaluate(req: dict, state: dict | None = None, signals=DEFAULT, timeout: float = TIMEOUT_S) -> dict[str, Signal]:
    state = state or {}
    tareas = {asyncio.ensure_future(fn(req, state)): fn.__name__ for fn in signals}
    hechas, pendientes = await asyncio.wait(tareas, timeout=timeout)
    for t in pendientes:
        t.cancel()
    out = {}
    for t in hechas:
        try:
            s = t.result()
            out[s.name] = s
        except Exception:                                # noqa: BLE001 — una señal rota = ausente
            continue
    return out
