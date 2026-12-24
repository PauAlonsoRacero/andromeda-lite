"""eval/std/externos.py — benchmarks que necesitan el harness OFICIAL de sus autores (no se reimplementan):
τ²-bench (simulador de usuario), BFCL multi-turn (clases ejecutables), Terminal-Bench 2.x y SWE-bench Verified (Docker).

Las órdenes viven en `eval/std/externos.json` (editable; NO verificadas aquí). Este módulo:
· comprueba que el CLI existe (y Docker si hace falta) → si no, «no_disponible» con lo que hay que instalar;
· avisa del tiempo y los recursos ANTES de lanzar (los opcionales pesados están apagados por defecto: solo con --incluir);
· lanza los pasos con un tope de tiempo, guarda la salida en eval/results/externos/<bench>-<modelo>-<fecha>/ y lee la cifra.
Simulador de usuario de τ²-bench: DECISIÓN 25-nov (lote EVALUAR-MODOS) — `python -m eval.evaluar` usa un modelo FIJO (el mejor
«Adaptado a Andromeda» instalado distinto del medido, o `--usuario-tau2`) y, si no hay, deja τ² «no disponible». Aquí (`python -m
eval.std`, avanzado) sin `--usuario-tau2` sigue siendo el MISMO modelo local (`usuario: "mismo"`). Se guarda cuál fue.
"""
from __future__ import annotations

import glob
import json
import shutil
import subprocess
import time
from pathlib import Path

from eval.std.registry import Benchmark, registrar
from eval.std.stats import resumen_binario, resumen_continuo

RAIZ = Path(__file__).resolve().parents[2]
CONFIG = Path(__file__).with_name("externos.json")


def config() -> dict:
    return {k: v for k, v in json.loads(CONFIG.read_text(encoding="utf-8")).items() if not k.startswith("_")}


def _dotted(d, clave: str):
    for k in clave.split("."):
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def leer_resultado(tipo: str, salida: Path, spec: dict, n: int | None) -> dict | None:
    """→ {"puntuacion", "ic95", "n", ...} o None si no se encontró. Formatos según la documentación de cada harness (a verificar)."""
    ficheros = sorted(glob.glob(str(salida / spec.get("glob", "**/*.json")), recursive=True))
    if tipo == "tau2_simulaciones":
        rec = []
        for f in ficheros:
            try:
                d = json.loads(Path(f).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for s in (d.get("simulations") or []) if isinstance(d, dict) else []:
                r = _dotted(s, "reward_info.reward")
                if isinstance(r, (int, float)):
                    rec.append(float(r))
        return {**resumen_continuo(rec), "metrica": "pass^1 (recompensa media)"} if rec else None
    if tipo == "swebench_informe":
        for f in ficheros:
            try:
                d = json.loads(Path(f).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            res = d.get("resolved_instances")
            tot = n or d.get("submitted_instances") or d.get("total_instances")
            if isinstance(res, int) and tot:
                return {**resumen_binario([True] * res + [False] * (int(tot) - res)), "metrica": "% resueltas"}
        return None
    if tipo == "clave_json":
        for f in ficheros:
            try:
                v = _dotted(json.loads(Path(f).read_text(encoding="utf-8")), spec["clave"])
            except (OSError, ValueError):
                continue
            if isinstance(v, (int, float)):
                return {"puntuacion": round(float(v) if v <= 1 else float(v) / 100, 4), "ic95": [None, None], "n": n,
                        "ic_metodo": "no disponible (cifra agregada del harness)"}
        return None
    return None


def _docker_ok() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def ejecutar_externo(bid: str, b: Benchmark, ctx, *, correr=subprocess.run, which=shutil.which, docker_ok=_docker_ok) -> dict:
    from eval.std.runners import base_resultado, no_disponible
    spec = config()[bid]
    if not which(spec["cli"]):
        return no_disponible(b, ctx, f"falta el harness oficial «{spec['cli']}»: {spec['instalar']}")
    if spec.get("docker") and not docker_ok():
        return no_disponible(b, ctx, "Docker no está disponible o no está en marcha")
    n = ctx.n
    usuario = ctx.opciones.get("usuario_tau2") or (ctx.modelo if spec.get("usuario") == "mismo" else spec.get("usuario"))
    fecha = time.strftime("%Y%m%d-%H%M%S")
    salida = Path(ctx.opciones.get("dir_externos") or RAIZ / "eval" / "results" / "externos") / f"{bid}-{ctx.modelo.replace(':', '_')}-{fecha}"
    salida.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    log = []
    for paso in spec["pasos"]:
        argv = [a.format(modelo=ctx.modelo, usuario=usuario, n=n if n is not None else 1000000, salida=salida, fecha=fecha) for a in paso]
        try:
            cp = correr(argv, capture_output=True, text=True, timeout=float(ctx.opciones.get("tope_externo_s", 6 * 3600)))
            log.append({"argv": argv[:3], "rc": cp.returncode})
            (salida / "salida.log").open("a", encoding="utf-8").write((cp.stdout or "")[-20000:] + (cp.stderr or "")[-20000:])
            if cp.returncode != 0:
                break
        except subprocess.TimeoutExpired:
            log.append({"argv": argv[:3], "rc": "tope_de_tiempo"})
            break
    r = leer_resultado(spec["resultado"]["tipo"], salida, spec["resultado"], n)
    res = base_resultado(b, ctx, dataset={"dataset": bid, "commit": None, "revision": "la del harness oficial", "huella": None},
                         n_items=(r or {}).get("n") or n or 0, segundos=round(time.monotonic() - t0, 1))
    res["pasos"] = log
    res["salida"] = str(salida.relative_to(RAIZ)) if salida.is_relative_to(RAIZ) else str(salida)
    if bid == "tau2":
        res["submetricas"]["simulador_usuario"] = usuario
    if r is None:
        res.update(estado="externo_sin_cifra", motivo="el harness terminó sin un resultado legible: revisa salida.log y "
                   "eval/std/externos.json (formato no verificado)")
        return res
    res.update(puntuacion=r["puntuacion"], ic95=r["ic95"], ic_metodo=r.get("ic_metodo"))
    if not spec.get("verificado"):
        res["avisos"].append("Orden y formato de resultado del harness oficial NO verificados en este equipo: revisa la salida.")
    return res


def _reg(bid, familia, metrica, items, seg, opcional, aviso):
    spec = config()[bid]
    b = Benchmark(bid, spec["nombre"], "publica", familia, metrica, "harness oficial", items, seg, opcional=opcional,
                  requiere=("externo:" + spec["cli"],) + (("docker",) if spec.get("docker") else ()), aviso=aviso)

    async def fn(bb, ctx, _bid=bid):
        return ejecutar_externo(_bid, bb, ctx)
    b.ejecutar = fn
    registrar(b)


_reg("tau2", "agentes", "pass^1", {"estandar": 20, "completo": None}, 150, False,
     "Simulador de usuario = modelo local fijo (en submetricas.simulador_usuario): lo publicado usa GPT-4.1 u otro como usuario.")
_reg("bfcl_multi_turn", "funciones", "exactitud multi-turn", {"estandar": 50, "completo": None}, 60, False,
     "Necesita el handler de BFCL para tu modelo local.")
_reg("terminal_bench", "agentes_terminal", "% tareas resueltas", {"estandar": 10, "completo": None}, 1200, True,
     "PESADO: Docker y ~10–30 min por tarea con un modelo local; imágenes de varios GB. Solo con --incluir terminal_bench.")
_reg("swe_bench_verified", "ingenieria", "% resueltas", {"estandar": 10, "completo": None}, 2400, True,
     "PESADO: Docker, imágenes de varios GB por tarea y ~20–60 min por instancia. Solo con --incluir swe_bench_verified.")
