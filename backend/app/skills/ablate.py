"""skills/ablate.py — `andromeda skill ablate <skill>`: evaluación pareada SIN skill (A) frente a CON skill (B) (1.2).

Casos: `<skill>/evals/cases.json`
  {"skill": "<id>", "version": 1, "cases": [
     {"id": "…", "prompt": "…", "should_activate": true, "assertions": [{"type": "contains", "value": "…"}]},     # de 2 a 5
     {"id": "…", "prompt": "…", "should_activate": false}]}                                                        # al menos 1
Aserciones: contains, not_contains, regex, max_chars, json y `script` ({"type": "script", "value": "scripts/x.py"}: la salida del modelo
se guarda en un archivo y pasa solo si el script de la skill termina con código 0). Un tipo desconocido no aprueba nunca.

Qué se mide
  · Activación: con el router REAL. Los casos positivos deben activarla y los negativos no. No necesita modelo.
  · Calidad: cada caso positivo se ejecuta `runs` veces en cada brazo, alternando cuál va primero para que la caché del modelo no
    favorezca a ninguno. Cada llamada es una conversación nueva, sin memoria ni herramientas, y la única diferencia es el cuerpo de la
    skill. Los scripts de comprobación corren en una carpeta temporal propia y sin red si el equipo puede aislarla.
  · Por brazo: tasa de éxito, tokens medios (los que declara el proveedor) y segundos medios.
Sello (`verdict`, puro): modelo real, activación perfecta, más aciertos con la skill que sin ella, ningún caso peor y al menos la mitad
de los intentos bien. Con pocos casos solo se ven diferencias grandes: el sello dice «ayuda en estos casos con este modelo», no más.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable
from pathlib import Path

CASES_FILE = "evals/cases.json"
POS_MIN, POS_MAX, NEG_MIN = 2, 5, 1
ASSERTIONS = ("contains", "not_contains", "regex", "max_chars", "json", "script")
RUNS = 3
MIN_SUCCESS = 0.5


# ── modelos ─────────────────────────────────────────────────────────────────────────────────────────────────────────
class SimModel:
    """Determinista para tests: `fn(messages, seed) -> texto`. No mide nada de un modelo."""
    real = False

    def __init__(self, fn: Callable[[list[dict], int], str], name: str = "sim"):
        self.fn, self.name = fn, name

    def generate(self, messages: list[dict], seed: int) -> dict:
        txt = self.fn(messages, seed)
        return {"text": txt, "tokens_in": sum(len(m["content"]) for m in messages) // 4, "tokens_out": len(txt) // 4,
                "tokens_source": "estimado (sim)"}


class OllamaModel:
    real = True

    def __init__(self, model: str, base: str | None = None, timeout: float = 300.0, temperature: float = 0.0):
        from app.ollama_resolver import ollama_url
        self.model, self.base, self.timeout, self.name = model, (base or ollama_url()).rstrip("/"), timeout, f"ollama:{model}"
        self.temperature = temperature

    async def _post(self, payload: dict) -> dict:
        from app.providers import single_model
        from app.security.netpolicy import guarded_client
        async with single_model.generation_slot(self.base, self.model), guarded_client("skill_ablation", timeout=self.timeout) as client:   # un solo LLM cargado
            r = await client.post(f"{self.base}/api/chat", json=payload)
        r.raise_for_status()
        return r.json()

    def generate(self, messages: list[dict], seed: int) -> dict:
        d = asyncio.run(self._post({"model": self.model, "messages": messages, "stream": False,
                                    "options": {"seed": seed, "temperature": self.temperature}}))
        return {"text": (d.get("message") or {}).get("content") or "", "tokens_in": d.get("prompt_eval_count"),
                "tokens_out": d.get("eval_count"), "tokens_source": "proveedor"}


# ── casos ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def validate_cases(data, folder: Path) -> list[str]:
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        return ["debe ser {\"skill\": …, \"version\": 1, \"cases\": […]}"]
    err = []
    folder = Path(folder)
    if data.get("skill") != folder.name:
        err.append(f"«skill» debe ser «{folder.name}»")
    casos = [c for c in data["cases"] if isinstance(c, dict)]
    if len(casos) != len(data["cases"]):
        err.append("cada caso debe ser un objeto")
    ids = [c.get("id") for c in casos]
    if len(set(map(str, ids))) != len(ids) or not all(isinstance(i, str) and i for i in ids):
        err.append("cada caso necesita un «id» propio")
    for c in casos:
        if not isinstance(c.get("prompt"), str) or not c["prompt"].strip():
            err.append(f"{c.get('id')}: falta «prompt»")
        if not isinstance(c.get("should_activate"), bool):
            err.append(f"{c.get('id')}: «should_activate» debe ser true o false")
    pos = [c for c in casos if c.get("should_activate") is True]
    neg = [c for c in casos if c.get("should_activate") is False]
    if not POS_MIN <= len(pos) <= POS_MAX:
        err.append(f"{len(pos)} casos positivos (se piden de {POS_MIN} a {POS_MAX})")
    if len(neg) < NEG_MIN:
        err.append("falta al menos un caso negativo (should_activate: false)")
    for c in pos:
        asserts = c.get("assertions")
        if not isinstance(asserts, list) or not asserts:
            err.append(f"{c.get('id')}: un caso positivo necesita «assertions»")
            continue
        for a in asserts:
            t = a.get("type") if isinstance(a, dict) else None
            if t not in ASSERTIONS:
                err.append(f"{c.get('id')}: aserción desconocida {t!r}")
            elif t == "regex":
                try:
                    re.compile(str(a.get("value")))
                except re.error as exc:
                    err.append(f"{c.get('id')}: regex no válida ({exc})")
            elif t == "script" and not (str(a.get("value", "")).startswith("scripts/") and ".." not in str(a["value"])
                                        and (folder / str(a["value"])).is_file()):
                err.append(f"{c.get('id')}: el script «{a.get('value')}» no existe en la skill")
    return err


def load_cases(folder: Path) -> dict:
    """Lee y valida. ValueError con todos los problemas si algo no cuadra."""
    f = Path(folder) / CASES_FILE
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"falta {CASES_FILE}") from exc
    except ValueError as exc:
        raise ValueError(f"{CASES_FILE} no es JSON válido: {exc}") from exc
    if (err := validate_cases(d, Path(folder))):
        raise ValueError("; ".join(err))
    return d


# ── aserciones ──────────────────────────────────────────────────────────────────────────────────────────────────────
def extract_json(text: str) -> str | None:
    """El JSON de una respuesta: el texto entero, un bloque ``` o el tramo de la primera llave a la última."""
    cands = [text, *re.findall(r"```(?:json)?\s*\n(.*?)```", text, re.S)]
    if (m := re.search(r"[\[{].*[\]}]", text, re.S)):
        cands.append(m.group(0))
    for c in cands:
        try:
            if isinstance(json.loads(c), (dict, list)):
                return c.strip()
        except ValueError:
            continue
    return None


def check(assertion: dict, text: str) -> bool:
    """Aserciones que no ejecutan nada (las comparte eval/skills_gate.py)."""
    t, v = assertion.get("type"), assertion.get("value")
    if t == "contains":
        return str(v).lower() in text.lower()
    if t == "not_contains":
        return str(v).lower() not in text.lower()
    if t == "regex":
        return re.search(str(v), text, re.I | re.M) is not None
    if t == "json":
        return extract_json(text) is not None
    if t == "max_chars":
        return len(text) <= int(v)
    return False                                             # tipo desconocido: no se aprueba por defecto


ScriptRunner = Callable[[Path, str, list[str], dict[str, bytes]], "tuple[int | None, str]"]


def _passes(case: dict, text: str, folder: Path, run_script: ScriptRunner) -> list[bool]:
    out = []
    for a in case["assertions"]:
        if a["type"] != "script":
            out.append(check(a, text))
            continue
        code, _ = run_script(folder, a["value"], ["inputs/salida.json"], {"salida.json": (extract_json(text) or text).encode("utf-8")})
        out.append(code == 0)
    return out


# ── ejecución ───────────────────────────────────────────────────────────────────────────────────────────────────────
def activation(registry, skill_id: str, cases: list[dict]) -> dict:
    fallos = []
    for c in cases:
        ids = [s.id for s in registry.match(c["prompt"], k=1)]
        if (skill_id in ids) != c["should_activate"]:
            fallos.append({"id": c["id"], "esperado": c["should_activate"], "activada": ids[0] if ids else None})
    return {"n": len(cases), "ok": not fallos, "fallos": fallos}


def _arm(rows: list[dict]) -> dict:
    n = len(rows) or 1
    tok = [r["tokens"] for r in rows if r["tokens"] is not None]
    return {"n": len(rows), "exito": round(sum(r["ok"] for r in rows) / n, 3),
            "tokens": round(sum(tok) / len(tok), 1) if tok else None, "segundos": round(sum(r["seconds"] for r in rows) / n, 2)}


def verdict(act: dict, rows: list[dict], *, model_real: bool) -> dict:
    """Decide el sello a partir de los resultados. Pura: mismas entradas, mismo veredicto."""
    motivos = []
    a, b = [r for r in rows if r["arm"] == "without"], [r for r in rows if r["arm"] == "with"]
    sa, sb = sum(r["ok"] for r in a), sum(r["ok"] for r in b)
    if not act["ok"]:
        motivos.append("activación: " + ", ".join(f["id"] for f in act["fallos"]))
    if not b or len(a) != len(b):
        motivos.append("sin resultados comparables")
    else:
        if sb <= sa:
            motivos.append(f"no mejora: {sb}/{len(b)} con la skill y {sa}/{len(a)} sin ella")
        if sb / len(b) < MIN_SUCCESS:
            motivos.append(f"éxito con la skill por debajo de {MIN_SUCCESS:.0%}")
        peor = [c for c in dict.fromkeys(r["case"] for r in rows)
                if sum(r["ok"] for r in b if r["case"] == c) < sum(r["ok"] for r in a if r["case"] == c)]
        if peor:
            motivos.append("empeora en: " + ", ".join(peor))
    if any(r["error"] for r in rows):
        motivos.append("hubo llamadas fallidas al modelo: repite la medición")
    if not model_real:
        motivos.append("sin modelo real: no se concede el sello")
    return {"verified": not motivos, "reasons": motivos}


def run(registry, skill_id: str, model, *, runs: int = RUNS, seed: int = 7, progress: Callable[[str], None] | None = None,
        run_script: ScriptRunner | None = None) -> dict:
    """`model=None` → solo activación. `run_script` = quien ejecuta las aserciones `script` (execution.skill_scripts.check_output). KeyError si la skill no existe, ValueError si sus casos no valen."""
    sk = registry.get(skill_id)
    if sk is None:
        raise KeyError(skill_id)
    folder = Path(sk.path).parent
    casos = load_cases(folder)["cases"]
    act = activation(registry, skill_id, casos)
    rows: list[dict] = []
    if model is not None and run_script is None and any(a["type"] == "script" for c in casos for a in c.get("assertions") or []):
        raise ValueError("estos casos usan un script de comprobación y no se ha indicado quién lo ejecuta")
    if model is not None:
        body, _ = registry.body_for(sk, model=getattr(model, "model", None))
        pos = [c for c in casos if c["should_activate"]]
        try:
            model.generate([{"role": "user", "content": "Responde solo: listo"}], seed)       # calentamiento: la carga no cuenta como tiempo
        except Exception as exc:                          # noqa: BLE001 — sin modelo no hay medición
            raise RuntimeError(f"el modelo no responde: {str(exc)[:200]}") from exc
        for i in range(runs):
            for j, c in enumerate(pos):
                orden = ("without", "with") if (i + j) % 2 == 0 else ("with", "without")
                for arm in orden:
                    msgs = ([{"role": "system", "content": f"[Skill activa: {skill_id}]\n{body}"}] if arm == "with" else [])
                    msgs.append({"role": "user", "content": c["prompt"]})
                    t0 = time.perf_counter()
                    try:
                        g, error = model.generate(msgs, seed + i), None
                    except Exception as exc:              # noqa: BLE001 — una llamada fallida es un intento fallido, y se dice
                        g, error = {"text": ""}, str(exc)[:200]
                    seg = time.perf_counter() - t0
                    txt = g.get("text") or ""
                    checks = _passes(c, txt, folder, run_script) if txt.strip() else [False]
                    tok = None if g.get("tokens_in") is None else int(g["tokens_in"]) + int(g.get("tokens_out") or 0)
                    rows.append({"case": c["id"], "run": i + 1, "arm": arm, "ok": all(checks), "checks": checks, "tokens": tok,
                                 "seconds": round(seg, 3), "error": error, "output": txt[:4000]})
                    if progress:
                        progress(f"{c['id']} · intento {i + 1}/{runs} · {'con' if arm == 'with' else 'sin'} skill · {'bien' if all(checks) else 'mal'}")
    real = bool(getattr(model, "real", False))
    return {"skill": skill_id, "model": getattr(model, "name", None), "model_real": real, "runs": runs, "seed": seed, "activation": act,
            "arms": {k: _arm([r for r in rows if r["arm"] == k]) for k in ("without", "with")},
            "verdict": verdict(act, rows, model_real=real), "rows": rows}
