"""eval/std/scoring.py — puntuadores OFICIALES (o su réplica fiel y documentada) de los benchmarks públicos.

Fuentes de cada regla (replicadas, no importadas: aquí no hay red ni dependencias nuevas):
· MMLU-Pro  — `evaluate_from_local.py` de TIGER-AI-Lab: «answer is (X)» → «Answer: X» → última letra A–J aislada. Si no hay
  letra, el script oficial elige una AL AZAR; aquí cuenta como fallo y se informa `sin_respuesta` (diferencia esperada ≤ 1/10 de
  esos casos).
· GPQA / ARC (opción múltiple) — plantilla y regex de `openai/simple-evals` (`Answer: X`, sin distinguir mayúsculas).
· GSM8K — respuesta de referencia tras «####»; extracción «Answer: N» y, si no hay, el ÚLTIMO número (como el filtro
  «flexible-extract» de lm-evaluation-harness). Comparación numérica sin comas ni «$».
· MATH-500 — último `\\boxed{…}` y equivalencia `is_equiv` de Hendrycks et al. (normalización de cadenas). El grader de PRM800K
  añade equivalencia simbólica con sympy: este puntuador es igual o MÁS ESTRICTO (aviso en el resultado).
· AIME — entero 0–999 (boxed o «Answer:»), igualdad exacta.
"""
from __future__ import annotations

import re

# ── opción múltiple ─────────────────────────────────────────────────────────────────────────────────────────────────────
def mmlu_pro_extraer(texto: str) -> str | None:
    m = re.search(r"answer is \(?([A-J])\)?", texto)
    if m:
        return m.group(1)
    m = re.search(r".*[aA]nswer:\s*([A-J])", texto)
    if m:
        return m.group(1)
    m = re.search(r"\b[A-J]\b(?!.*\b[A-J]\b)", texto, re.DOTALL)
    return m.group(0) if m else None


SIMPLE_EVALS_MC = re.compile(r"(?i)Answer[ \t]*:[ \t]*\$?([A-J])\$?")


def mc_extraer(texto: str, letras: str = "ABCD") -> str | None:
    m = SIMPLE_EVALS_MC.findall(texto or "")
    m = [x.upper() for x in m if x.upper() in letras]
    return m[-1] if m else None


# ── números ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
_NUM = re.compile(r"-?[$]?\d[\d,]*(?:\.\d+)?")


def _num(s: str) -> float | None:
    s = (s or "").replace(",", "").replace("$", "").strip().rstrip(".")
    try:
        return float(s)
    except ValueError:
        return None


def gsm8k_referencia(answer: str) -> str:
    return answer.split("####")[-1].strip().replace(",", "")


def gsm8k_extraer(texto: str) -> str | None:
    m = re.findall(r"(?i)(?:Answer|The answer is)\s*[:：]?\s*\**\s*(-?[$]?\d[\d,]*(?:\.\d+)?)", texto or "")
    if m:
        return m[-1].replace(",", "").replace("$", "")
    todos = _NUM.findall(texto or "")
    return todos[-1].replace(",", "").replace("$", "").rstrip(".") if todos else None


def numero_igual(a: str | None, b: str | None) -> bool:
    x, y = _num(a or ""), _num(b or "")
    return x is not None and y is not None and abs(x - y) < 1e-6


# ── MATH (Hendrycks) ────────────────────────────────────────────────────────────────────────────────────────────────────
def last_boxed_only_string(s: str) -> str | None:
    idx = s.rfind("\\boxed")
    if idx < 0:
        idx = s.rfind("\\fbox")
        if idx < 0:
            return None
    if s[idx:].startswith("\\boxed "):
        return "\\boxed " + s[idx + 7:].split("$")[0].strip()
    abiertas, i = 0, idx
    while i < len(s):
        if s[i] == "{":
            abiertas += 1
        elif s[i] == "}":
            abiertas -= 1
            if abiertas == 0:
                return s[idx:i + 1]
        i += 1
    return None


def remove_boxed(s: str | None) -> str | None:
    if s is None:
        return None
    if s.startswith("\\boxed "):
        return s[len("\\boxed "):]
    for izq in ("\\boxed{", "\\fbox{"):
        if s.startswith(izq) and s.endswith("}"):
            return s[len(izq):-1]
    return None


def _fix_fracs(string: str) -> str:
    substrs = string.split("\\frac")
    new_str = substrs[0]
    for substr in substrs[1:]:
        new_str += "\\frac"
        if substr and substr[0] == "{":
            new_str += substr
        else:
            if len(substr) < 2:
                return string
            a, b = substr[0], substr[1]
            if b != "{":
                new_str += "{" + a + "}{" + b + "}" + substr[2:]
            else:
                new_str += "{" + a + "}" + b + substr[2:]
    return new_str


def _fix_a_slash_b(string: str) -> str:
    if len(string.split("/")) != 2:
        return string
    a, b = string.split("/")
    try:
        ia, ib = int(a), int(b)
    except ValueError:
        return string
    if string != f"{ia}/{ib}":
        return string
    return "\\frac{" + str(ia) + "}{" + str(ib) + "}"


def _remove_right_units(string: str) -> str:
    if "\\text{ " in string:
        partes = string.split("\\text{ ")
        return partes[0] if len(partes) == 2 else string
    return string


def _fix_sqrt(string: str) -> str:
    if "\\sqrt" not in string:
        return string
    splits = string.split("\\sqrt")
    out = splits[0]
    for sp in splits[1:]:
        out += ("\\sqrt{" + sp[0] + "}" + sp[1:]) if sp and sp[0] != "{" else "\\sqrt" + sp
    return out


def strip_string(string: str) -> str:
    for a, b in (("\n", ""), ("\\!", ""), ("\\\\", "\\"), ("tfrac", "frac"), ("dfrac", "frac"), ("\\left", ""), ("\\right", ""),
                 ("^{\\circ}", ""), ("^\\circ", ""), ("\\$", "")):
        string = string.replace(a, b)
    string = _remove_right_units(string)
    string = string.replace("\\%", "").replace("%", "")
    string = string.replace(" .", " 0.").replace("{.", "{0.")
    if not string:
        return string
    if string[0] == ".":
        string = "0" + string
    if len(string.split("=")) == 2 and len(string.split("=")[0]) <= 2:
        string = string.split("=")[1]
    string = _fix_sqrt(string)
    string = string.replace(" ", "")
    string = _fix_fracs(string)
    if string == "0.5":
        string = "\\frac{1}{2}"
    return _fix_a_slash_b(string)


def is_equiv(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return False
    try:
        return strip_string(a) == strip_string(b)
    except Exception:                                   # noqa: BLE001 — como el original: si falla, comparación literal
        return a == b


def math_extraer(texto: str) -> str | None:
    r = remove_boxed(last_boxed_only_string(texto or ""))
    if r is not None:
        return r
    m = re.findall(r"(?im)^\s*Answer\s*:\s*(.+?)\s*$", texto or "")
    return m[-1].strip().strip("$") if m else None


def aime_extraer(texto: str) -> int | None:
    r = math_extraer(texto)
    if r is None:
        return None
    m = re.search(r"-?\d+", r.replace(",", ""))
    return int(m.group(0)) if m else None
