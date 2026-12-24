"""features.py — señales del prompt (P23/P34): tokens, código, matemáticas, tipo de tarea, historial."""
from __future__ import annotations

import re
from dataclasses import dataclass

CHARS_PER_TOKEN = 3.2          # hipótesis del maestro; se calibra con prompt_eval_count real (calibrate_tokens)
_calib = {"factor": CHARS_PER_TOKEN, "n": 0}


@dataclass
class Features:
    tokens: int
    code: bool
    math: bool
    task: str                  # chat | code | writing | analysis | translation | extraction
    has_image: bool = False
    needs_tools: bool = False
    history_turns: int = 0
    explicit_level: str | None = None


def calibrate_tokens(chars: int, prompt_eval_count: int) -> float:
    """Media móvil del ratio caracteres/token con datos reales de Ollama."""
    if chars > 0 and prompt_eval_count > 0:
        r = chars / prompt_eval_count
        _calib["factor"] = (_calib["factor"] * _calib["n"] + r) / (_calib["n"] + 1)
        _calib["n"] = min(_calib["n"] + 1, 200)
    return _calib["factor"]


_CODE = re.compile(r"```|\bdef \w+\(|\bclass \w+|traceback|\bfunction\b|=>|\bimport \w+|#include|SELECT .* FROM|"
                   r"\b(refactor|debug|bug|código|code|script|regex|sql|python|javascript|typescript)\b", re.I)
_MATH = re.compile(r"\b(integral|derivada|ecuación|equation|probabilidad|probability|demuestra|prove|matriz|matrix)\b|\d+\s*[\^*/]\s*\d+", re.I)
_TASK = [("translation", re.compile(r"\b(traduce|translate|tradução|übersetze)\b", re.I)),
         ("extraction", re.compile(r"\b(extrae|extract|lista los|list the|saca)\b", re.I)),
         ("code", _CODE),
         ("writing", re.compile(r"\b(escribe|redacta|write|draft|compose|ensayo|essay|carta|letter)\b", re.I)),
         ("analysis", re.compile(r"\b(analiza|analyze|compara|compare|evalúa|evaluate|por qué|why|explica|explain)\b", re.I))]
_EXPLICIT = re.compile(r"\b(piensa (a fondo|bien|despacio)|think (hard|carefully)|máxima potencia|ultra)\b|\b(rápido|quick answer|en una línea)\b", re.I)


def extract(prompt: str, *, images: int = 0, needs_tools: bool = False, history: list | None = None) -> Features:
    p = prompt or ""
    task = next((name for name, pat in _TASK if pat.search(p)), "chat")
    m = _EXPLICIT.search(p)
    explicit = None
    if m:
        explicit = "ultra" if m.group(1) else "low"
    return Features(tokens=int(len(p) / _calib["factor"]) + 1, code=bool(_CODE.search(p)), math=bool(_MATH.search(p)),
                    task=task, has_image=images > 0, needs_tools=needs_tools, history_turns=len(history or []),
                    explicit_level=explicit)
