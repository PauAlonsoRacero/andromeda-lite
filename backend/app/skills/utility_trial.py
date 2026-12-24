"""skills/utility_trial.py — AND-234: prueba de utilidad de una skill (con/sin skill y nueva/vigente) con veredicto por script.

Todo lo que toca un modelo es INYECTABLE (`executor`, `scorer`, `judge`, `verifier`): los tests usan falsos; no hay llamadas facturables.

  · `executor(task, skill_text|None) -> str`: ejecuta la tarea de verdad (agente independiente en producción) con ese texto de skill.
  · `scorer(task, output) -> float` en [0, 1]: puntuación objetiva (por defecto: cobertura de `expected` en la salida).
  · `judge(task, x, y) -> {"winner": "x"|"y"|"tie", "claims": [{"about": "x"|"y", "claim": str}]}`: comparación A CIEGAS; solo ve dos
    textos con etiquetas neutras x/y, en orden aleatorio por tarea (semilla fija → reproducible) y sin pistas de origen.
  · `verifier(task, claim, outputs) -> bool`: una acusación factual del juez se verifica antes de contar el voto; sin verificador, el
    voto con acusaciones no verificadas se descarta.

Reglas del veredicto (`decide`, puro y determinista, sin modelo): la nueva gana solo si es ESTRICTAMENTE mejor (media mayor) sin regresión
en ninguna tarea (ni en desarrollo ni en reservadas); empate → la más corta (un empate que alarga se rechaza); si no, gana la vigente.
Con ≥ 4 tareas se separan desarrollo y reservadas (mitad y mitad, reparto determinista por semilla). La revisión humana del diff sigue siendo
obligatoria: `needs_human_review` siempre True.
Límite honesto: con pocas tareas solo se detectan diferencias grandes (`min_detectable` lo dice).
"""
from __future__ import annotations

import hashlib
import json
import random
from typing import Callable

MIN_TASKS = 4
EPS = 1e-9


class TooFewTasks(ValueError):
    pass


def default_scorer(task: dict, output: str) -> float:
    exp = [str(x).lower() for x in task.get("expected", []) if str(x).strip()]
    if not exp:
        return 0.0
    low = (output or "").lower()
    return sum(1 for x in exp if x in low) / len(exp)


def split_tasks(tasks: list[dict], seed: int | str = 0) -> tuple[list[dict], list[dict]]:
    """Desarrollo / reservadas: orden por hash(semilla, id) y reparto alterno (mitad y mitad)."""
    if len(tasks) < MIN_TASKS:
        raise TooFewTasks(f"se necesitan ≥ {MIN_TASKS} tareas (hay {len(tasks)})")
    orden = sorted(tasks, key=lambda t: hashlib.sha256(f"{seed}:{t['id']}".encode()).hexdigest())
    return orden[0::2], orden[1::2]


def _arm_len(text: str | None) -> int:
    return len(text or "")


def _blind_order(seed, task_id) -> bool:
    """True = la rama A va en la posición x. Depende solo de (semilla, tarea): reproducible y sin relación con el origen."""
    return random.Random(f"{seed}:{task_id}").random() < 0.5


def run_arm(tasks, text, executor, scorer) -> dict:
    outs, scores = {}, {}
    for t in tasks:
        o = executor(t, text)
        outs[t["id"]] = o
        scores[t["id"]] = float(scorer(t, o))
    return {"outputs": outs, "scores": scores}


def blind_judge(tasks, out_a, out_b, judge, verifier, seed) -> dict:
    """Votos del juez a ciegas. Devuelve {a, b, tie, discarded, seen} (`seen` = lo que vio el juez, para auditarlo)."""
    tally = {"a": 0, "b": 0, "tie": 0, "discarded": 0, "seen": []}
    for t in tasks:
        a_first = _blind_order(seed, t["id"])
        x, y = (out_a[t["id"]], out_b[t["id"]]) if a_first else (out_b[t["id"]], out_a[t["id"]])
        tally["seen"].append({"task": t["id"], "keys": ["task", "x", "y"]})
        r = judge({"id": t["id"], "prompt": t.get("prompt", "")}, x, y) or {}
        claims = r.get("claims") or []
        if claims and not all(verifier is not None and verifier(t, c, {"x": x, "y": y}) for c in claims):
            tally["discarded"] += 1                       # acusación factual sin verificar → el voto no cuenta
            continue
        w = r.get("winner", "tie")
        if w == "tie" or w not in ("x", "y"):
            tally["tie"] += 1
        elif (w == "x") == a_first:
            tally["a"] += 1
        else:
            tally["b"] += 1
    return tally


def decide(new: dict, cur: dict, new_len: int, cur_len: int, *, dev_ids: list, held_ids: list) -> dict:
    """Veredicto puro. `new`/`cur` = {id: puntuación}. Gana la nueva solo si es estrictamente mejor sin regresión; empate → la más corta."""
    ids = list(dev_ids) + list(held_ids)
    regress = [i for i in ids if new[i] < cur[i] - EPS]
    improved = [i for i in ids if new[i] > cur[i] + EPS]
    mean = lambda d, s: sum(d[i] for i in s) / len(s)       # noqa: E731
    out = {"regressions": regress, "improved": improved, "mean_new": round(mean(new, ids), 4), "mean_cur": round(mean(cur, ids), 4),
           "dev": {"new": round(mean(new, dev_ids), 4), "cur": round(mean(cur, dev_ids), 4)},
           "held": {"new": round(mean(new, held_ids), 4), "cur": round(mean(cur, held_ids), 4)}}
    if regress:
        v = "gana_vigente"
    elif out["mean_new"] > out["mean_cur"] + EPS and out["held"]["new"] >= out["held"]["cur"] - EPS:
        v = "gana_nueva"
    elif not improved:                                     # empate exacto en todas las tareas
        v = "empate_gana_nueva_mas_corta" if new_len < cur_len else "empate_gana_vigente"
    else:
        v = "gana_vigente"                                 # mejora en unas tareas sin superar la media o sin sostener las reservadas
    out["verdict"] = v
    out["winner"] = "new" if v in ("gana_nueva", "empate_gana_nueva_mas_corta") else "current"
    return out


def trial(new_text: str | None, current_text: str | None, tasks: list[dict], executor: Callable, *, scorer: Callable = default_scorer,
          judge: Callable | None = None, verifier: Callable | None = None, seed: int | str = 0) -> dict:
    """Compara `new_text` con `current_text` (None = sin skill). Reproducible con la misma semilla y los mismos falsos."""
    dev, held = split_tasks(tasks, seed)
    todas = dev + held
    a = run_arm(todas, new_text, executor, scorer)
    b = run_arm(todas, current_text, executor, scorer)
    res = decide(a["scores"], b["scores"], _arm_len(new_text), _arm_len(current_text),
                 dev_ids=[t["id"] for t in dev], held_ids=[t["id"] for t in held])
    res.update({"seed": seed, "n_tasks": len(todas), "dev_ids": [t["id"] for t in dev], "held_ids": [t["id"] for t in held],
                "scores_new": a["scores"], "scores_cur": b["scores"], "needs_human_review": True,
                "min_detectable": round(1 / len(held), 3)})        # con n reservadas, un salto menor que 1/n no se distingue del ruido
    if judge is not None:
        j = blind_judge(todas, a["outputs"], b["outputs"], judge, verifier, seed)
        res["judge"] = j
        if res["winner"] == "new" and j["b"] > j["a"] and res["verdict"] == "gana_nueva":
            res["verdict"], res["winner"] = "gana_vigente", "current"      # el juez ve peor la nueva y los números no la salvan
            res["judge_override"] = True
    return res


def skill_utility(skill_text: str, tasks: list[dict], executor: Callable, **kw) -> dict:
    """¿Aporta la skill? Con skill frente a SIN skill. `remove` = marcar para eliminar (ya acierta sin ella, o empeora)."""
    r = trial(skill_text, None, tasks, executor, **kw)
    if r["verdict"] == "gana_nueva":
        r["utility"], r["remove"] = "aporta", False
    elif r["regressions"] and r["mean_new"] < r["mean_cur"] - EPS:
        r["utility"], r["remove"] = "empeora", True
    else:
        r["utility"], r["remove"] = "sin_ganancia", True
    return r


def main(argv: list[str] | None = None) -> int:
    """Script reproducible sobre resultados GRABADOS: `python -m app.skills.utility_trial datos.json`.
    datos.json = {"seed": 0, "new_len": n, "cur_len": m, "dev_ids": [...], "held_ids": [...], "scores_new": {id: s}, "scores_cur": {id: s}}.
    Imprime el veredicto como JSON (mismas entradas → mismo veredicto)."""
    import sys
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("uso: python -m app.skills.utility_trial datos.json", file=sys.stderr)
        return 2
    d = json.loads(open(args[0], encoding="utf-8").read())
    r = decide(d["scores_new"], d["scores_cur"], int(d["new_len"]), int(d["cur_len"]), dev_ids=d["dev_ids"], held_ids=d["held_ids"])
    print(json.dumps(r, ensure_ascii=False, sort_keys=True))
    return 0 if r["winner"] == "new" else 1


if __name__ == "__main__":
    raise SystemExit(main())
