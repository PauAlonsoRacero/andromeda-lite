#!/usr/bin/env python3
"""mod03_calibrar.py — MOD-03: deriva, de forma reproducible, los valores por defecto de SELECCIÓN DE MODELO por nivel de potencia
a partir de mediciones reales, sin escribir ningún modelo ni cifra de memoria en el código.

  python scripts/mod03_calibrar.py                                   # propone (no escribe) con lo que haya en eval/results/
  python scripts/mod03_calibrar.py --escribir                        # escribe config/models_default_calibrated.json
  python scripts/mod03_calibrar.py --desde-medicion mi_mac.json --escribir   # recalibra SOLO con el JSON de tu notebook de mediciones
  python scripts/mod03_calibrar.py --desde-medicion mi_mac.json --con-repo   # ... añadiendo lo que hay en eval/results/

Fuentes (se reconocen por su CONTENIDO, no por el nombre; se descubren en `eval/results/` o en lo que le pases):
  · notebook de mediciones (`andromeda-mediciones*.ipynb` → JSON con `hw`, `velocidad`, `prefijo`, `tools`, `kv_medida`, `instalados`)
  · `eval/inference_bench.py` real (`source: real`, con `hardware`)
  · `eval/tools/ondemand*.py` en vivo (`modelo` + `resumen`) y `eval/tools/kvcache.py` (`modelo` + `resultados`): sin equipo declarado
Lo que decide si un modelo medido sirve vive en `config/mod03_criterios.json` (umbrales de diseño = hipótesis declaradas). Cada resultado
vale SOLO para el equipo medido (`models.calibration.hw_key`: CPU + RAM). Un modelo al que le falta un dato requerido queda
«indeterminado» y NO se recomienda. La salida es determinista: mismas fuentes + mismos criterios → mismo archivo.
Lo que sigue siendo hipótesis (otras franjas de memoria, ctx/batch, umbrales, fracción de memoria utilizable) se lista en `hypotheses`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.models import calibration as cal  # noqa: E402

RESULTS = ROOT / "eval" / "results"
TABLA = ROOT / "config" / "models_default.yaml"
EN_ESPERA = ROOT / "config" / "mod03_en_espera.json"


# ── descubrimiento por contenido ─────────────────────────────────────────────────────────────────────────────────────────
def clasificar(d) -> str | None:
    if not isinstance(d, dict):
        return None
    if isinstance(d.get("hw"), dict) and any(k in d for k in ("velocidad", "prefijo", "tools", "kv_medida")):
        return "mediciones"
    if d.get("source") == "real" and isinstance(d.get("results"), list) and isinstance(d.get("hardware"), dict):
        return "inference_bench"
    if isinstance(d.get("modelo"), str) and isinstance(d.get("resumen"), dict):
        return "tools_vivo"
    if isinstance(d.get("modelo"), str) and isinstance(d.get("resultados"), dict) and "estable" in d["resultados"]:
        return "kvcache"
    return None


def en_espera() -> dict[str, str]:
    """{archivo: motivo} de las mediciones de una carpeta que esperan a repetirse. Pasar el archivo con --desde-medicion sí lo usa."""
    return json.loads(EN_ESPERA.read_text(encoding="utf-8"))["archivos"] if EN_ESPERA.is_file() else {}


def descubrir(rutas: list[Path]) -> list[dict]:
    """Lista de {ruta, tipo, datos, sha256} de los JSON reconocibles (en orden de nombre: reproducible)."""
    out = []
    for r in rutas:
        r = Path(r)
        archivos = sorted(f for f in r.glob("*.json") if f.name not in en_espera()) if r.is_dir() else [r]
        for f in archivos:
            try:
                raw = f.read_bytes()
                d = json.loads(raw.decode("utf-8"))
            except (OSError, ValueError):
                continue
            tipo = clasificar(d)
            if tipo:
                out.append({"archivo": f.name, "tipo": tipo, "datos": d, "sha256": hashlib.sha256(raw).hexdigest()[:16]})
    return out


# ── lectura de métricas ──────────────────────────────────────────────────────────────────────────────────────────────────
def params_de_etiqueta(modelo: str) -> float | None:
    """Parámetros (B) leídos de la etiqueta del modelo («…:14b»). Solo como proxy de capacidad cuando no consta el tamaño medido."""
    m = re.search(r"(\d+(?:\.\d+)?)b\b", modelo.lower().split(":", 1)[-1] if ":" in modelo else modelo.lower())
    return float(m.group(1)) if m else None


def _acierto(txt) -> tuple[int, int] | None:
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", str(txt or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def _mediana(xs):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return round(statistics.median(xs), 3) if xs else None


def metricas_notebook(d: dict) -> dict[str, dict]:
    modelos: dict[str, dict] = {}
    emb = {m for m, v in (d.get("instalados") or {}).items() if isinstance(v, dict) and v.get("embedding")} | set((d.get("embeddings") or {}))
    for m, v in (d.get("velocidad") or {}).items():
        if isinstance(v, dict):
            modelos.setdefault(m, {}).update({k: v[k] for k in ("tok_s", "ttft_ms") if isinstance(v.get(k), (int, float))})
    for m, v in (d.get("prefijo") or {}).items():
        pe = (v or {}).get("pe_ms") or []
        if len(pe) == 2 and pe[0]:
            modelos.setdefault(m, {})["prefix_ratio"] = round(pe[1] / pe[0], 3)
    for m, v in (d.get("tools") or {}).items():
        nat, est = _acierto(((v or {}).get("nativo") or {}).get("acierto")), _acierto(((v or {}).get("estructurado") or {}).get("acierto"))
        efectivo, via = (nat, "nativo") if nat else (est, "estructurado")        # Andromeda usa el estructurado si el modelo no declara tools
        if efectivo:
            modelos.setdefault(m, {}).update({"tool_k": efectivo[0], "tool_n": efectivo[1], "tool_via": via})
    for m, v in (d.get("kv_medida") or {}).items():
        if isinstance(v, dict) and isinstance(v.get("mib_1k_medido"), (int, float)):
            modelos.setdefault(m, {})["kv_mib_1k"] = round(v["mib_1k_medido"], 1)
    for m, v in (d.get("instalados") or {}).items():
        gb = v.get("gb") if isinstance(v, dict) else v
        if isinstance(gb, (int, float)) and m in modelos:
            modelos[m]["size_gb"] = round(float(gb), 2)
    return {m: v for m, v in modelos.items() if m not in emb}


def metricas_bench(d: dict) -> dict[str, dict]:
    por: dict[str, list] = {}
    for r in d.get("results", []):
        por.setdefault(r.get("model"), []).append(r.get("median") or {})
    out = {}
    for m, ms in por.items():
        o = {"tok_s": _mediana([x.get("tokens_per_s") for x in ms]), "ttft_ms": _mediana([x.get("ttft_ms") for x in ms])}
        vr = [x.get("vram_bytes") for x in ms if x.get("vram_bytes")]
        if vr:
            o["size_gb"] = round(max(vr) / 2**30, 2)
        out[m] = {k: v for k, v in o.items() if v is not None}
    return out


def metricas_tools_vivo(d: dict) -> dict:
    k = n = 0
    for v in d["resumen"].values():
        e = (v or {}).get("exito_por_intento") or {}
        k, n = k + int(e.get("k", 0)), n + int(e.get("n", 0))
    return {d["modelo"]: {"tool_k": k, "tool_n": n, "tool_via": "vivo(todos los modos)"}} if n else {}


def metricas_kvcache(d: dict) -> dict:
    if not d["resultados"].get("_senal_valida"):
        return {}
    a = (d["resultados"].get("estable") or {}).get("ahorro_tiempo")
    return {d["modelo"]: {"prefix_saving": a}} if isinstance(a, (int, float)) else {}


# ── evaluación contra los criterios ──────────────────────────────────────────────────────────────────────────────────────
def evaluar(met: dict, crit: dict, perfil: str) -> dict:
    u, req = crit["umbrales"], crit["perfiles"][perfil]["requeridos"]
    ok: dict[str, bool | None] = {}
    ok["tok_s"] = None if met.get("tok_s") is None else met["tok_s"] >= u["tok_s_min"]
    if met.get("ttft_ms") is not None and ok["tok_s"] is not None:
        ok["tok_s"] = ok["tok_s"] and met["ttft_ms"] <= u["ttft_ms_max"]
    if met.get("prefix_ratio") is not None:
        ok["prefix_reuse"] = met["prefix_ratio"] <= u["prefix_reuse_time_ratio_max"]
    elif met.get("prefix_saving") is not None:
        ok["prefix_reuse"] = met["prefix_saving"] >= u["prefix_reuse_time_saving_min"]
    else:
        ok["prefix_reuse"] = None
    if met.get("tool_n", 0) >= u["tool_success_min_n"]:
        ok["tool_success"] = met["tool_k"] / met["tool_n"] >= u["tool_success_min"]
    else:
        ok["tool_success"] = None
    falla = sorted(k for k in req if ok.get(k) is False)
    falta = sorted(k for k in req if ok.get(k) is None)
    return {"cumple": not falla and not falta, "falla": falla, "indeterminado": falta, "criterios": {k: ok[k] for k in sorted(ok)}}


def _capacidad(met: dict) -> tuple[float, str]:
    if met.get("size_gb"):
        return met["size_gb"], "size_gb medido"
    p = params_de_etiqueta(met.get("_modelo", ""))
    return (p or 0.0), "parámetros de la etiqueta (proxy)"


def recomendar(models: dict, perfil: str) -> dict | None:
    cand = [(m, v) for m, v in models.items() if v["veredictos"][perfil]["cumple"]]
    if not cand:
        return None
    def clave(item):
        m, v = item
        cap, _ = _capacidad({**v["metricas"], "_modelo": m})
        return (-cap, -(v["metricas"].get("tok_s") or 0), m)
    m, v = sorted(cand, key=clave)[0]
    cap, por = _capacidad({**v["metricas"], "_modelo": m})
    return {"model": m, "size_gb": v["metricas"].get("size_gb"), "ordenado_por": por, "perfil": perfil,
            "alternativas": sorted(x for x, _ in cand if x != m)}


# ── equipo, presupuesto y franja ─────────────────────────────────────────────────────────────────────────────────────────
def equipo_de(fuente: dict) -> dict | None:
    d = fuente["datos"]
    if fuente["tipo"] == "mediciones":
        h = d["hw"]
        return {"cpu": h.get("cpu"), "ram_gb": h.get("ram_gb"), "ollama": h.get("ollama_version"), "wired_limit_mb": h.get("wired_limit_mb"),
                "gpu_budget_gb": h.get("gpu_budget_gb")}
    if fuente["tipo"] == "inference_bench":
        h = d["hardware"]
        return {"cpu": h.get("cpu") or h.get("gpu") or h.get("machine"), "ram_gb": h.get("ram_gb"), "ollama": None, "wired_limit_mb": None,
                "gpu_budget_gb": None}
    return None


def presupuesto(eq: dict) -> tuple[float | None, str]:
    try:
        w = float(str(eq.get("wired_limit_mb") or "").strip() or 0)
    except ValueError:
        w = 0
    if w > 0:
        return round(w / 1024, 1), "iogpu.wired_limit_mb medido (solo lectura)"
    if eq.get("gpu_budget_gb"):
        return float(eq["gpu_budget_gb"]), "presupuesto de GPU declarado en la medición"
    try:
        from types import SimpleNamespace
        from app.models import defaults
        cpu = str(eq.get("cpu") or "").lower()
        hw = SimpleNamespace(ram_total_gb=float(eq.get("ram_gb") or 0), acceleration="metal" if cpu.startswith("apple") else "", os="Darwin" if cpu.startswith("apple") else "",
                             total_vram_gb=0, ram_available_gb=float(eq.get("ram_gb") or 0), gpus=[])
        b = defaults.memory_budget(hw, machine="arm64" if cpu.startswith("apple") else "x86_64")
        return b.gb, "estimado por models.defaults.memory_budget (SUPOSICIÓN, no medido)"
    except Exception:                                      # noqa: BLE001
        return None, "sin dato"


def calibrar(fuentes: list[dict], crit: dict, tabla: dict | None = None) -> dict:
    if tabla is None:
        import yaml
        tabla = yaml.safe_load(TABLA.read_text(encoding="utf-8"))
    por_equipo: dict[str, dict] = {}
    sin_equipo: dict[str, dict] = {}
    usadas = []
    acum_tools: dict[str, list] = {}                     # varios resultados del mismo modelo se SUMAN (herramientas) o se promedian por mediana (caché)
    acum_kv: dict[str, list] = {}
    for f in fuentes:
        eq = equipo_de(f)
        met = {"mediciones": metricas_notebook, "inference_bench": metricas_bench, "tools_vivo": metricas_tools_vivo, "kvcache": metricas_kvcache}[f["tipo"]](f["datos"])
        usadas.append({"archivo": f["archivo"], "tipo": f["tipo"], "sha256": f["sha256"], "con_equipo": bool(eq)})
        if f["tipo"] == "tools_vivo":
            for m, v in met.items():
                t = acum_tools.setdefault(m, [0, 0, f["archivo"]])
                t[0], t[1] = t[0] + v["tool_k"], t[1] + v["tool_n"]
            continue
        if f["tipo"] == "kvcache":
            for m, v in met.items():
                acum_kv.setdefault(m, []).append((v["prefix_saving"], f["archivo"]))
            continue
        if eq:
            key = cal.hw_key(eq.get("cpu"), eq.get("ram_gb"))
            e = por_equipo.setdefault(key, {"eq": eq, "modelos": {}, "fuentes": [], "fecha": ""})
            e["fuentes"].append(f["archivo"])
            e["fecha"] = max(e["fecha"], str(f["datos"].get("fecha") or ""))
            tgt = e["modelos"]
        else:
            tgt = sin_equipo
        for m, v in met.items():
            tgt.setdefault(m, {"metricas": {}, "origen": {}})["metricas"].update(v)
            for k in v:
                tgt[m]["origen"][k] = f["archivo"]
    for m, (k, n, arch) in sorted(acum_tools.items()):
        sin_equipo.setdefault(m, {"metricas": {}, "origen": {}})["metricas"].update({"tool_k": k, "tool_n": n, "tool_via": "vivo(todos los modos y ejecuciones)"})
    for m, vs in sorted(acum_kv.items()):
        sin_equipo.setdefault(m, {"metricas": {}, "origen": {}})["metricas"]["prefix_saving"] = _mediana([v for v, _ in vs])
    maquinas = []
    for key in sorted(por_equipo):
        e = por_equipo[key]
        modelos = {}
        for m in sorted(set(e["modelos"]) | set(sin_equipo)):
            propios = e["modelos"].get(m, {"metricas": {}, "origen": {}})
            ajenos = sin_equipo.get(m, {"metricas": {}, "origen": {}})
            met = {**{k: v for k, v in ajenos["metricas"].items()}, **propios["metricas"]}          # lo medido en este equipo manda
            prestadas = sorted(k for k in ajenos["metricas"] if k not in propios["metricas"])
            if not e["modelos"].get(m):
                continue                                                                            # solo modelos medidos en ESTE equipo
            modelos[m] = {"metricas": met, "metricas_sin_equipo_declarado": prestadas,
                          "veredictos": {p: evaluar(met, crit, p) for p in sorted(crit["perfiles"])}}
        bud, origen = presupuesto(e["eq"])
        fila = next(({"min_gb": r["min_gb"], "max_gb": r["max_gb"]} for r in tabla["rows"] if bud is not None and r["min_gb"] <= bud < r["max_gb"]), None)
        rec = {p: recomendar(modelos, p) for p in sorted(crit["perfiles"])}
        evidencia = []
        for p, r in rec.items():
            if r:
                mm = modelos[r["model"]]["metricas"]
                trozos = [f"{k}={mm[k]}" for k in ("tok_s", "prefix_ratio", "prefix_saving", "tool_k", "tool_n") if k in mm]
                evidencia.append(f"{p}: {r['model']} ({', '.join(trozos)}) en {', '.join(e['fuentes'])}")
        maquinas.append({"machine": {"key": key, "cpu": e["eq"].get("cpu"), "ram_gb": e["eq"].get("ram_gb")}, "ollama": e["eq"].get("ollama"),
                         "fecha_medicion": e["fecha"] or None, "budget_gb": bud, "budget_origen": origen, "fila_de_tabla": fila,
                         "fuentes": sorted(set(e["fuentes"])), "models": modelos, "recommended": rec, "evidence": evidencia})
    return {"version": 1, "criterios": crit, "fuentes": sorted(usadas, key=lambda x: x["archivo"]), "machines": maquinas,
            "derivado_de_datos": ["velocidad de generación por modelo", "reutilización del prefijo entre peticiones", "acierto de herramientas",
                                  "elección entre los modelos MEDIDOS de ese equipo que cumplen los criterios"],
            "hypotheses": hipotesis(maquinas, tabla)}


def hipotesis(maquinas: list[dict], tabla: dict) -> list[str]:
    filas_medidas = {(m["fila_de_tabla"] or {}).get("min_gb") for m in maquinas if any(x for x in m["recommended"].values())}
    h = ["umbrales de config/mod03_criterios.json (velocidad mínima, acierto de herramientas, reutilización del prefijo): hipótesis de diseño",
         "ordenar por tamaño/parámetros como proxy de capacidad: no hay medición de calidad de respuesta",
         "la fracción de memoria utilizable en memoria unificada (models.defaults.APPLE_UNIFIED_FRACTION) sigue siendo suposición salvo que la medición traiga iogpu.wired_limit_mb"]
    for r in tabla["rows"]:
        if r["min_gb"] not in filas_medidas:
            h.append(f"franja [{r['min_gb']}, {r['max_gb']}) GB de config/models_default.yaml: sin medición en un equipo de esa franja (sigue la tabla)")
    try:
        from app.core import inference_evidence as ev
        sin_medir = [e["key"] for e in ev.load().get("defaults", []) if e.get("status") == "hypothesis"]
        if sin_medir:
            h.append(f"valores de inferencia de config/inference_measured.json ({len(sin_medir)} en «hypothesis»: ctx, batch, keep_alive, hilos, flash attention, KV): "
                     "sin `inference-live-*.json` del equipo; la KV medida da el coste de memoria por contexto, no el mejor valor")
    except Exception:                                      # noqa: BLE001
        pass
    return h


# ── salida ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
def a_markdown(c: dict) -> str:
    L = ["# MOD-03 · calibración propuesta", ""]
    if not c["machines"]:
        return "\n".join(L + ["Sin mediciones con equipo declarado: no se propone nada (todo sigue siendo hipótesis).", ""])
    for m in c["machines"]:
        L += [f"## Equipo {m['machine']['key']} · {m['machine']['cpu']} · {m['machine']['ram_gb']} GB · Ollama {m['ollama']}",
              f"presupuesto {m['budget_gb']} GB ({m['budget_origen']}) · franja {m['fila_de_tabla']}", "", "| modelo | tok/s | prefijo | herramientas | chat | agente |", "|---|---|---|---|---|---|"]
        for n, v in m["models"].items():
            x = v["metricas"]
            pre = f"2ª/1ª={x['prefix_ratio']}" if "prefix_ratio" in x else (f"ahorro {round(x['prefix_saving'] * 100)} %" if "prefix_saving" in x else "—")
            if any(k.startswith("prefix") for k in v["metricas_sin_equipo_declarado"]):
                pre += " (*)"
            tl = f"{x['tool_k']}/{x['tool_n']} {x.get('tool_via', '')}" if "tool_n" in x else "—"
            if any(k.startswith("tool") for k in v["metricas_sin_equipo_declarado"]):
                tl += " (*)"
            def est(p):
                e = v["veredictos"][p]
                return "sí" if e["cumple"] else ("?" + ",".join(e["indeterminado"]) if not e["falla"] else "no:" + ",".join(e["falla"]))
            L.append(f"| {n} | {x.get('tok_s', '—')} | {pre} | {tl} | {est('chat')} | {est('agente')} |")
        L += ["", "Recomendado: " + "; ".join(f"{p}→{(r or {}).get('model', 'ninguno')}" for p, r in m["recommended"].items()), ""]
    L += ["(*) dato de un resultado SIN equipo declarado (`eval/results`): se atribuye por nombre de modelo; no es evidencia de este equipo.", "", "## Sigue siendo hipótesis"] + [f"- {h}" for h in c["hypotheses"]] + [""]
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--desde-medicion", action="append", type=Path, help="JSON del notebook de mediciones de TU equipo (repetible); por defecto usa solo estos")
    ap.add_argument("--con-repo", action="store_true", help="con --desde-medicion, añade además lo que haya en eval/results/")
    ap.add_argument("--results-dir", type=Path, default=RESULTS)
    ap.add_argument("--criterios", type=Path, default=cal.CRITERIA)
    ap.add_argument("--salida", type=Path, default=cal.CALIBRATED)
    ap.add_argument("--escribir", action="store_true", help="escribe --salida (por defecto solo muestra la propuesta)")
    ap.add_argument("--json", action="store_true", help="muestra el JSON en vez del resumen")
    a = ap.parse_args(argv)
    rutas = list(a.desde_medicion or [])
    if not rutas or a.con_repo:
        rutas.append(a.results_dir)
    fuentes = descubrir(rutas)
    for r in a.desde_medicion or []:
        if not any(f["archivo"] == Path(r).name for f in fuentes):
            print(f"{r}: no se reconoce como una medición (¿es el JSON del notebook?)", file=sys.stderr)
            return 2
    crit = json.loads(Path(a.criterios).read_text(encoding="utf-8"))
    c = calibrar(fuentes, crit)
    if Path(a.results_dir) in rutas:
        for f, motivo in en_espera().items():
            print(f"en espera, no se usa: {f} ({motivo})", file=sys.stderr)
    if a.escribir:
        Path(a.salida).write_text(json.dumps(c, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"escrito {a.salida}")
    print(json.dumps(c, ensure_ascii=False, indent=1, sort_keys=True) if a.json else a_markdown(c))
    return 0


if __name__ == "__main__":
    sys.exit(main())
