"""eval/leaderboard.py — NEW-99 (leaderboard PROPIO del harness) y NEW-88 (comparador de modelos), sobre resultados YA medidos.

    python -m eval.leaderboard                                   # todos los eval/results/harness-multi-*.json reales (no «sim»)
    python -m eval.leaderboard A.json B.json --guardar           # → eval/results/leaderboard-<fecha>.{json,md}
    python -m eval.leaderboard --modelos qwen3:8b,gemma4:12b --guardar   # comparador → comparacion-modelos-<fecha>.{json,md}

No mide nada ni llama a Ollama: lee las unidades del banco (`eval.harness_multi`, que ya mide los modelos UNO DETRÁS DE OTRO con
`single_model`, con los mismos casos y la misma config). Reglas:
  · una tabla por MÁQUINA (`hardware.hw_id`); dos máquinas NUNCA se mezclan ni se comparan como experimento pareado (Mac M4 Max 48 GB
    y Windows RTX 5070 Ti 16 GB se miden y se leen por separado; la que falte sale como «sin medir»);
  · dentro de una máquina, solo comparten tabla los resultados con la MISMA configuración (hash de los bancos, perfil, repeticiones,
    suites, modos, temperaturas, num_ctx, rondas, concurrencia y versión del harness): si no, son grupos distintos;
  · latencias separadas: inferencia (tiempo del modelo según Ollama) frente a runtime (pared − modelo: harness, herramientas y cola),
    prefill (lectura del prompt) frente a decode (generación), frío (la unidad cargó el modelo) frente a caliente;
  · se registran commit, versión del harness y de Ollama, digest del modelo, hashes de los bancos, semilla (o «no fijada»),
    repeticiones, fallos y la fuente;
  · el orden de las filas es por éxito medido y NO es un ranking: con IC 95 % solapados no hay diferencia demostrada;
  · leaderboards externos: solo se importan con metadatos y licencia recuperables; si no, se registran «no accesible», sin ranking.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
for _p in (RAIZ, RAIZ / "backend"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from eval.comparar import wilson  # noqa: E402

RESULTS = RAIZ / "eval" / "results"
VERSION = 1
NOTA_MAQUINAS = ("Cada máquina es un experimento aparte: sus tablas no se combinan ni se comparan fila a fila como experimento pareado "
                 "(otro hardware, otra memoria y, a menudo, otra cuantización).")
NOTA_ORDEN = "Orden por éxito medido, no ranking: si los IC 95 % se solapan no hay diferencia demostrada."
# Máquinas de referencia del proyecto (maestro-delta v1.4 · CONTRATO): se comprueba si hay medición de cada una; no se extrapola.
OBJETIVOS = {"mac-m4max-48": "Mac M4 Max 48 GB", "win-rtx5070ti-16": "Windows RTX 5070 Ti 16 GB"}
# Registro de leaderboards externos. Solo se importan cifras con método, fecha/versión y licencia recuperables.
EXTERNOS = [{"id": "harness-leaderboard", "url": "https://huggingface.co/spaces/joelniklaus/harness-leaderboard",
             "estado": "no_accesible", "motivo": "solo se recuperó la página shell: sin tabla, ranking ni método verificable",
             "licencia": None, "metadatos": None, "ranking": None, "revisado": "2026-11 (registro de fuentes, maestro-delta v1.4)"}]
CAMPOS_EXTERNO = ("url", "metodo", "fecha", "version", "licencia", "filas")


def importar_externo(meta: dict) -> dict:
    """Entrada de leaderboard externo. Sin método, fecha/versión, licencia o filas → «rechazado», sin cifras ni ranking."""
    falta = [k for k in CAMPOS_EXTERNO if not meta.get(k)]
    if falta:
        return {"url": meta.get("url"), "estado": "rechazado", "motivo": "faltan: " + ", ".join(falta), "ranking": None, "filas": None}
    return {**{k: meta[k] for k in CAMPOS_EXTERNO}, "estado": "importado", "ranking": None,
            "nota": "cifras de sus autores: no prueban resultados en Andromeda ni en estas máquinas"}


def maquina(hw: dict | None) -> dict:
    hw = hw or {}
    so, cpu, gpu = str(hw.get("os") or ""), str(hw.get("cpu") or ""), str(hw.get("gpu") or "")
    ram, vram = hw.get("ram_gb"), hw.get("vram_gb")
    objetivo = None
    if so == "Darwin" and "M4 Max" in cpu and ram and round(float(ram)) == 48:
        objetivo = "mac-m4max-48"
    elif so == "Windows" and "5070" in gpu.replace(" ", "") and "Ti" in gpu.replace(" ", ""):
        objetivo = "win-rtx5070ti-16"
    partes = [so or "?", cpu or hw.get("machine") or "", gpu, f"{ram:g} GB RAM" if isinstance(ram, (int, float)) else "",
              f"{vram:g} GB VRAM" if isinstance(vram, (int, float)) else ""]
    return {"hw_id": hw.get("hw_id") or "desconocido", "etiqueta": OBJETIVOS.get(objetivo) or " · ".join(p for p in partes if p),
            "objetivo": objetivo}


def config(res: dict) -> dict:
    p, c = res.get("parametros") or {}, res.get("comparabilidad") or {}
    return {"tareas_sha": c.get("tareas_sha"), "perfil": p.get("perfil"), "reps": p.get("reps"), "suites": sorted(p.get("suites") or []),
            "tool_modes": sorted(p.get("tool_modes") or []), "temperaturas": p.get("temperaturas"), "num_ctx": p.get("num_ctx"),
            "max_rondas": p.get("max_rondas"), "concurrencia": p.get("concurrencia"), "harness_version": p.get("harness_version"),
            "tools_version": c.get("tools_version")}


def _clave(cfg: dict) -> str:
    return json.dumps(cfg, sort_keys=True, ensure_ascii=False, default=str)


def _media(xs):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return round(statistics.fmean(xs), 3) if xs else None


def _tps(n, s):
    return round(n / s, 2) if n and s else None


def fila(res: dict, modelo: str, fuente: str) -> dict:
    from eval.harness_multi import no_aplica
    us = [u for u in res.get("unidades") or [] if u.get("modelo") == modelo and not no_aplica(u)]
    n, k = len(us), sum(1 for u in us if u.get("exito"))
    lo, hi = wilson(k, n)
    inf = [u.get("inferencia") or {} for u in us]
    modelo_s = [i.get("modelo_s_total") for i in inf]
    runtime = []
    for u, i in zip(us, inf, strict=True):
        pared = i.get("pared_s_total") if i.get("pared_s_total") is not None else u.get("segundos")
        if isinstance(pared, (int, float)) and isinstance(i.get("modelo_s_total"), (int, float)):
            runtime.append(max(0.0, pared - i["modelo_s_total"]))
    frias = [i for i in inf if (i.get("recargas") or 0) > 0]
    calientes = [i for i in inf if i.get("llamadas_con_tiempos") and not i.get("recargas")]
    rec = [u.get("recursos") or {} for u in us]
    mem = [r.get("rss_ollama_runner_pico_mb") or r.get("rss_ollama_pico_mb") for r in rec]
    mb = (res.get("modelos") or {}).get(modelo) or {}
    p = res.get("parametros") or {}
    c = res.get("comparabilidad") or {}
    return {"modelo": modelo, "fuente": fuente, "n": n, "exitos": k, "fallos": n - k,
            "exito": round(k / n, 3) if n else None, "ic95": [None if lo is None else round(lo, 3), None if hi is None else round(hi, 3)],
            "errores_total": sum(sum((u.get("errores") or {}).values()) for u in us),
            "latencia": {"pared_p50_s": _p50([u.get("segundos") for u in us]),
                         "inferencia_s_media": _media(modelo_s), "runtime_s_media": _media(runtime),
                         "prefill_tok_s": _tps(sum(int(i.get("lectura_tokens") or 0) for i in inf), sum(float(i.get("lectura_s") or 0) for i in inf)),
                         "decode_tok_s": _tps(sum(int(i.get("generacion_tokens") or 0) for i in inf), sum(float(i.get("generacion_s") or 0) for i in inf)),
                         "frio": {"unidades": len(frias), "carga_s_media": _media([i.get("carga_s_total") for i in frias]),
                                  "ttft_s_media": _media([x for i in frias for x in (i.get("ttft_s") or [])[:1]])},
                         "caliente": {"unidades": len(calientes), "ttft_s_media": _media([x for i in calientes for x in (i.get("ttft_s") or [])])},
                         "ttft_aprox": any(i.get("ttft_aprox") for i in inf)},
            "memoria": {"ollama_rss_pico_mb": max((m for m in mem if isinstance(m, (int, float))), default=None),
                        "ram_sistema_pico_mb": max((r.get("ram_pico_mb") for r in rec if isinstance(r.get("ram_pico_mb"), (int, float))), default=None),
                        "fuente": "medido (--monitor)" if any(rec) else "no medido (sin --monitor)"},
            "versiones": {"commit": c.get("commit"), "harness": p.get("harness_version"), "ollama": c.get("ollama_version"),
                          "digest": mb.get("digest"), "cuantizacion": (mb.get("ficha") or {}).get("cuantizacion")},
            "seed": p.get("seed") if p.get("seed") is not None else "no fijada",
            "repeticiones": p.get("reps"), "incidencias": len(res.get("incidencias") or [])}


def _p50(xs):
    xs = sorted(x for x in xs if isinstance(x, (int, float)))
    return round(statistics.median(xs), 3) if xs else None


def cargar(path: Path) -> dict | None:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("herramienta") == "eval.harness_multi" else None


def construir(paths: list[Path], *, modelos: list[str] | None = None) -> dict:
    out = {"version": VERSION, "generado": time.strftime("%Y-%m-%dT%H:%M:%S"), "maquinas": {}, "omitidos": [],
           "externos": EXTERNOS, "notas": [NOTA_MAQUINAS, NOTA_ORDEN]}
    for path in paths:
        res = cargar(path)
        if res is None:
            out["omitidos"].append({"fuente": str(Path(path).name), "motivo": "no es un resultado de eval.harness_multi"})
            continue
        if res.get("proveedor") != "ollama":
            out["omitidos"].append({"fuente": Path(path).name, "motivo": "proveedor simulado: no mide modelos"})
            continue
        m = maquina((res.get("comparabilidad") or {}).get("hardware"))
        maq = out["maquinas"].setdefault(m["hw_id"], {**m, "grupos": {}})
        cfg = config(res)
        g = maq["grupos"].setdefault(_clave(cfg), {"config": cfg, "fuentes": [], "filas": []})
        g["fuentes"].append(Path(path).name)
        for mod in sorted({u.get("modelo") for u in res.get("unidades") or [] if u.get("modelo")}):
            if modelos and mod not in modelos:
                continue
            g["filas"].append(fila(res, mod, Path(path).name))
    for maq in out["maquinas"].values():
        maq["grupos"] = list(maq["grupos"].values())
        for g in maq["grupos"]:
            g["filas"].sort(key=lambda f: (-(f["exito"] or 0), f["modelo"]))
    vistos = {maq.get("objetivo") for maq in out["maquinas"].values()}
    out["objetivos"] = {k: ("medido" if k in vistos else "sin medir") for k in OBJETIVOS}
    if modelos:
        out["comparacion"] = comparacion(out, modelos)
    return out


def comparacion(lb: dict, modelos: list[str]) -> dict:
    """NEW-88: ¿hay un grupo (misma máquina, mismos casos y config) que tenga TODOS los modelos pedidos? Solo ahí se comparan."""
    validos = []
    for hw, maq in lb["maquinas"].items():
        for g in maq["grupos"]:
            if set(modelos) <= {f["modelo"] for f in g["filas"]}:
                validos.append({"hw_id": hw, "maquina": maq["etiqueta"], "fuentes": g["fuentes"], "config": g["config"]})
    return {"modelos": modelos, "comparable": bool(validos), "grupos": validos,
            "motivo": None if validos else "ningún resultado mide esos modelos con los mismos casos y config en la misma máquina: "
                                           "mídelos juntos con `python -m eval.harness_multi --models " + ",".join(modelos) + "`"}


def _f(x, suf=""):
    return "—" if x is None else f"{x:g}{suf}" if isinstance(x, (int, float)) else str(x)


def a_markdown(lb: dict) -> str:
    L = ["# Leaderboard propio del harness (NEW-99)", "", f"_Generado {lb['generado']}._ " + " ".join(lb["notas"]), ""]
    L.append("Máquinas de referencia: " + " · ".join(f"{OBJETIVOS[k]}: **{v}**" for k, v in lb["objetivos"].items()))
    for maq in lb["maquinas"].values():
        L += ["", f"## {maq['etiqueta']} (`{maq['hw_id']}`)"]
        for i, g in enumerate(maq["grupos"], 1):
            c = g["config"]
            L += ["", f"### Grupo {i} · perfil {_f(c['perfil'])} · reps {_f(c['reps'])} · concurrencia {_f(c['concurrencia'])} · "
                      f"harness {_f(c['harness_version'])}", f"Bancos `{json.dumps(c['tareas_sha'], ensure_ascii=False)}` · fuentes: "
                      + ", ".join(g["fuentes"]), "",
                  "| Modelo | Éxito (IC 95 %) | n | Fallos | Inferencia s | Runtime s | Prefill tok/s | Decode tok/s | Frío carga s | "
                  "TTFT caliente s | RAM Ollama MB | Digest | Seed | Fuente |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
            for f in g["filas"]:
                la, me = f["latencia"], f["memoria"]
                L.append(f"| {f['modelo']} | {_f(f['exito'])} ({_f(f['ic95'][0])}–{_f(f['ic95'][1])}) | {f['n']} | {f['fallos']} | "
                         f"{_f(la['inferencia_s_media'])} | {_f(la['runtime_s_media'])} | {_f(la['prefill_tok_s'])} | {_f(la['decode_tok_s'])} | "
                         f"{_f(la['frio']['carga_s_media'])} | {_f(la['caliente']['ttft_s_media'])}{' ≈' if la['ttft_aprox'] else ''} | "
                         f"{_f(me['ollama_rss_pico_mb'])} | `{(f['versiones']['digest'] or '—')[:12]}` | {f['seed']} | {f['fuente']} |")
    L += ["", "## Leaderboards externos", ""]
    for e in lb["externos"]:
        L.append(f"- {e['url']}: **{e['estado']}** — {e.get('motivo') or ''} (ranking: no importado)")
    if lb.get("comparacion"):
        c = lb["comparacion"]
        L += ["", "## Comparación pedida (NEW-88)", "", f"Modelos: {', '.join(c['modelos'])} → "
              + ("comparables en: " + "; ".join(f"{g['maquina']} ({', '.join(g['fuentes'])})" for g in c["grupos"]) if c["comparable"]
                 else "NO comparables. " + c["motivo"])]
    if lb["omitidos"]:
        L += ["", "Omitidos: " + "; ".join(f"{o['fuente']} ({o['motivo']})" for o in lb["omitidos"])]
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("archivos", nargs="*", help="resultados de eval.harness_multi (por defecto, todos los reales de eval/results)")
    ap.add_argument("--modelos", default="", help="comparador (NEW-88): solo estos modelos y si son comparables")
    ap.add_argument("--guardar", action="store_true", help="escribe .json y .md en eval/results")
    ap.add_argument("--destino", default="", help="carpeta de salida (por defecto eval/results)")
    a = ap.parse_args(argv)
    paths = [Path(p) for p in a.archivos] or sorted(p for p in RESULTS.glob("harness-multi-*.json") if "-sim-" not in p.name)
    modelos = [m for m in a.modelos.split(",") if m]
    lb = construir(paths, modelos=modelos or None)
    md = a_markdown(lb)
    print(md)
    if a.guardar:
        dest = Path(a.destino) if a.destino else RESULTS
        base = dest / (("comparacion-modelos-" if modelos else "leaderboard-") + time.strftime("%Y%m%d"))
        from app.core.fsutil import atomic_write_text
        dest.mkdir(parents=True, exist_ok=True)
        atomic_write_text(base.with_suffix(".json"), json.dumps(lb, ensure_ascii=False, indent=1))
        atomic_write_text(base.with_suffix(".md"), md)
        print(f"Guardado: {base.with_suffix('.json')}")
    return 0 if not modelos or lb["comparacion"]["comparable"] else 2


if __name__ == "__main__":
    sys.exit(main())
