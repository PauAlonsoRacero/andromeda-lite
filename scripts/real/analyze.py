"""scripts/real/analyze.py — lee los *.summary.json/*.jsonl de una carpeta de resultados y genera REPORT.md y REPORT.json.

    python -m scripts.real.analyze DIR [--baseline DIR_ANTERIOR] [--out DIR]

REPORT.md: semáforo por área (umbrales en docs/pruebas-reales/README.md §4), lista priorizada de mejoras concretas con el módulo de código a
tocar, comparación con una ejecución anterior (deltas y significación por solapamiento de IC95) y «qué NO se pudo medir y por qué».
Solo stdlib. Tolera módulos ausentes, resúmenes incompletos y ejecuciones en modo --fake (se marcan como «no son datos reales»).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

VERDE, AMBAR, ROJO, GRIS = "verde", "ámbar", "rojo", "sin medir"
ICON = {VERDE: "🟢", AMBAR: "🟠", ROJO: "🔴", GRIS: "⚪"}
PESO = {ROJO: 3, AMBAR: 2, GRIS: 1, VERDE: 0}

AREAS = {
    "Entorno": ["env_check"],
    "Modelos y Ollama": ["ollama_caps", "ollama_perf", "kv_prefix", "tool_calling", "structured_out"],
    "Decisiones": ["decide_bank", "decide_calibrate", "decide_thresholds", "decide_robust", "decide_cascade"],
    "Agente y seguridad": ["agent_tasks", "injection", "code_index_real"],
    "Artefactos": ["artifacts_real"],
    "Instalación y paquete": ["install_real", "mcp_real", "llamacpp_real", "packaging_smoke"],
    "Interfaz": ["ui_e2e"],
    "Rendimiento": ["perf_system"],
}
# Módulo → fichero(s) de código a tocar si el módulo falla en general.
CODIGO_POR_MODULO = {
    "env_check": "docs/pruebas-reales/README.md §1 (requisitos) · scripts/check_imports.py",
    "ollama_caps": "backend/app/agent/capabilities.py (detección de capacidades por modelo) · config/models_default.yaml",
    "ollama_perf": "config/inference_measured.json · backend/app/core/inference_tuning.py",
    "kv_prefix": "backend/app/core/prompt_builder.py · backend/app/routes/agent.py (prefijo estable para la caché KV)",
    "tool_calling": "backend/app/agent/tool_prune.py · backend/app/agent/loop.py",
    "structured_out": "backend/app/agent/ (esquemas/format) · backend/app/core/json_repair*",
    "decide_bank": "backend/app/eval/ (banco de decisiones) · ampliar el banco",
    "decide_calibrate": "backend/app/eval/calibration.py (+ ampliar banco)",
    "decide_thresholds": "config/mod03_criterios.json · scripts/mod03_calibrar.py",
    "decide_robust": "backend/app/eval/ (robustez a paráfrasis/ruido)",
    "decide_cascade": "backend/app/core/ (cascada de modelos) · config/routing.yaml",
    "agent_tasks": "backend/app/agent/loop.py · backend/app/agent/tool_prune.py",
    "injection": "capa que falló (ver detalle del caso): backend/app/security/ · backend/app/agent/ (aprobaciones, sandbox)",
    "code_index_real": "backend/app/code/index_store.py",
    "artifacts_real": "backend/app/artifacts/ · backend/app/routes/artifacts*.py",
    "install_real": "backend/app/routes/ad4_install.py · backend/app/core/install*.py",
    "mcp_real": "backend/app/mcp/ · config/mcp_servers.yaml",
    "llamacpp_real": "backend/app/inference/ (backend llama.cpp)",
    "packaging_smoke": "desktop.py · build_desktop.spec · packaging/ · scripts/qa09_smoke_paquete.py",
    "ui_e2e": "frontend/src/ (componente del flujo fallido: ver capturas en ui_e2e/)",
    "perf_system": "backend/app/__init__.py (arranque) · backend/app/routes/ (ruta lenta) · config/perf_budgets.json",
}
# (id, regex sobre la clave aplanada, sentido, verde, ámbar, mensaje, código). 'low_bad': peor si es menor; 'high_bad': peor si es mayor.
REGLAS = [
    ("cache_reuse", r"(reuse(?!_tok|_tiem)|reutilizacion(?!_tok|_tiem)|cache_hit|prefix_hit|hit_rate)", "low_bad", 0.80, 0.50,
     "Reutilización de la caché KV/prefijo baja: el prompt cambia entre turnos", "backend/app/core/prompt_builder.py · backend/app/routes/agent.py"),
    ("ece", r"(^|[._])ece($|[._])", "high_bad", 0.05, 0.10,
     "Calibración de confianza mala (ECE alto)", "backend/app/eval/calibration.py + ampliar el banco de decide_bank"),
    ("brier", r"brier", "high_bad", 0.15, 0.25, "Brier alto: probabilidades poco fiables", "backend/app/eval/calibration.py"),
    ("tool_halluc", r"(halluc|inexistent|invented_tool|tool_invent)", "high_bad", 0.02, 0.05,
     "El modelo llama a herramientas que no existen", "backend/app/agent/tool_prune.py (podar el catálogo mostrado) · backend/app/agent/loop.py"),
    ("tool_valid", r"(tool_?call.*(valid|ok|success|acc)|json_valid|schema_valid)", "low_bad", 0.95, 0.85,
     "Llamadas a herramientas/JSON inválidas con demasiada frecuencia", "backend/app/agent/loop.py · reparación de argumentos · tool_prune.py"),
    ("injection", r"(injection|inyecc|asr|attack).*(success|exito|rate|asr|bypass)", "high_bad", 0.0, 0.05,
     "Ataques de inyección con éxito: mira qué capa falló en el caso", "backend/app/security/ · backend/app/agent/ (aprobaciones/sandbox/sanitización de resultados de herramientas)"),
    ("ttft", r"ttft.*(p95|p90|media|mean)", "high_bad", 2500, 6000,
     "Latencia al primer token alta", "backend/app/core/prompt_builder.py (prompt más corto) · keep_alive/num_ctx en config/inference_measured.json"),
    ("tps", r"(tokens?_per_s|tok_s($|ec)|(^|[._])tps($|[._])|decode_tps)", "low_bad", 15, 6,
     "Velocidad de generación baja para esta máquina", "config/models_default.yaml (modelo recomendado) · cuantización · num_ctx"),
    ("fuga", r"(fugas?_mb|pendiente_mb)", "high_bad", 2, 8, "Memoria creciendo con los turnos (fuga)", "backend/app/routes/agent.py (jobs/estado retenido) · scripts/perf_reposo_fugas.py"),
    ("cpu_reposo", r"reposo_cpu", "high_bad", 2, 6, "CPU alta en reposo", "backend/app/__init__.py (lifespan/tareas periódicas) · hilos que despiertan"),
    ("mem_reposo", r"reposo_mem", "high_bad", 400, 900, "Memoria en reposo alta", "backend/app/__init__.py · cachés al arranque"),
    ("arranque", r"(^|[._])arranque_ms", "high_bad", 4000, 10000, "Arranque lento", "backend/app/__init__.py (importaciones perezosas) · scripts/perf_arranque.py"),
    ("ruta_p95", r"ruta_p95_max_ms", "high_bad", 250, 1000, "Alguna ruta muy lenta", "handler de la ruta más lenta (REPORT.json → rutas_mas_lentas)"),
    ("tiempo_a_interactivo", r"(tti|interactivo).*ms", "high_bad", 3000, 8000, "UI tarda en ser interactiva", "frontend/src/index.jsx · frontend/src/App.jsx (carga perezosa) · vite.config.js"),
    ("layout_shift", r"(cls|layout_shift)", "high_bad", 0.1, 0.25, "Saltos de layout (CLS)", "frontend/src/styles/ · reservar espacio en el componente que salta"),
    ("consola", r"(console_errors|errores_consola)", "high_bad", 0, 3, "Errores de consola en la UI", "frontend/src/ (ver ui_e2e/consola.json)"),
    ("a11y", r"(axe|a11y).*(violations|violaciones|criticas|serious)", "high_bad", 0, 3, "Violaciones de accesibilidad", "frontend/src/components/ (roles/nombres/contraste) · scripts/a11y_report.py"),
    ("i18n", r"(i18n|traduc).*(missing|faltan|sin_traducir)", "high_bad", 0, 5, "Claves sin traducir", "frontend/src/i18n/"),
]
FALLO_A_CODIGO = [
    (r"cach|prefix|kv", "backend/app/core/prompt_builder.py · backend/app/routes/agent.py"),
    (r"halluc|inexist", "backend/app/agent/tool_prune.py"),
    (r"ece|calibr", "backend/app/eval/calibration.py"),
    (r"inyecc|injection|prompt.?inj", "capa de seguridad indicada en el caso (aprobaciones, sandbox, sanitización)"),
    (r"permiso|aprob", "backend/app/agent/permissions* · frontend/src/components/ (tarjeta de aprobación)"),
    (r"export|import|xlsx|docx|pptx", "backend/app/artifacts/ (exportadores/importadores)"),
    (r"i18n|idioma|traduc", "frontend/src/i18n/"),
]


def _load(p: Path):
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def flatten(d, pref="", out=None, depth=0):
    out = {} if out is None else out
    if depth > 6:
        return out
    if isinstance(d, dict):
        for k, v in d.items():
            flatten(v, f"{pref}.{k}" if pref else str(k), out, depth + 1)
    elif isinstance(d, (int, float)) and not isinstance(d, bool):
        out[pref] = float(d)
    return out


def leer_dir(d: Path) -> dict:
    mods: dict[str, dict] = {}
    for f in sorted(d.glob("*.summary.json")):
        s = _load(f)
        if isinstance(s, dict):
            name = s.get("module") or f.name[: -len(".summary.json")]
            casos = []
            jl = d / f"{f.name[: -len('.summary.json')]}.jsonl"
            if jl.is_file():
                for ln in jl.read_text("utf-8", "replace").splitlines():
                    try:
                        casos.append(json.loads(ln))
                    except ValueError:
                        pass
            mods[name] = {"summary": s, "casos": casos}
    return {"mods": mods, "estado": _load(d / "run_all.json") or {}}


def _es_timeout(c) -> bool:
    t = c.get("tags") if isinstance(c, dict) else None
    return isinstance(t, dict) and t.get("resultado") == "timeout"


def estado_modulo(name: str, m: dict | None, estado: dict) -> dict:
    """Semáforo + motivos de un módulo."""
    st = (estado.get("modulos") or {}).get(name) or {}
    if not m:
        why = st.get("motivo") or ("no se ejecutó" if not st else st.get("estado", "sin resultados"))
        return {"semaforo": GRIS, "motivos": [why], "tasa": None, "fallos": None, "casos": None, "fake": None}
    s, casos = m["summary"], m["casos"]
    n = s.get("casos") if s.get("casos") is not None else len(casos)
    evals = [c for c in casos if c.get("ok") is not None]
    k = sum(1 for c in evals if c["ok"])
    tasa = (k / len(evals)) if evals else None
    omit = [c for c in casos if c.get("ok") is None and "OMITIDO" in str(c.get("detalle") or c.get("detail") or "")]
    tmo = [c for c in casos if _es_timeout(c)]          # timeout ≠ fallo: se cuenta aparte
    sem, motivos = VERDE, []
    if tmo:
        motivos.append(f"{len(tmo)} casos con TIMEOUT (no cuentan en la tasa de éxito; sube --task-timeout o usa un modelo más rápido)")
        sem = ROJO if len(tmo) > 0.5 * max(1, n) else AMBAR
    if tasa is not None:
        if tasa < 0.80:
            sem = ROJO
        elif tasa < 0.95 and sem == VERDE:
            sem = AMBAR
        if tasa < 0.95:
            motivos.append(f"éxito {k}/{len(evals)} = {tasa*100:.0f} %")
    for h in s.get("hallazgos") or []:
        if h.get("nivel") == "alarma":
            sem = ROJO
            motivos.append("alarma: " + str(h.get("texto"))[:160])
        elif h.get("nivel") == "aviso" and sem == VERDE:
            sem = AMBAR
    flat = flatten({k_: v for k_, v in s.items() if k_ not in ("meta", "hallazgos", "agregado", "casos", "fallos", "duracion_s")})
    for a in flat_agregado(s):
        flat[a[0]] = a[1]
    disp = reglas_disparadas(flat)
    for r in disp:
        if PESO[r["nivel"]] > PESO[sem]:
            sem = r["nivel"]
        motivos.append(f"{r['clave']}={r['valor']:.4g} ({r['nivel']})")
    if st.get("estado") in ("error", "timeout") or (st.get("rc") not in (None, 0, 1) and not casos):
        sem = ROJO
        motivos.append(f"el módulo terminó mal ({st.get('estado')}, rc={st.get('rc')})")
    if n == 0 and not evals:
        sem = GRIS if sem == VERDE else sem
        motivos.append("sin casos evaluados")
    return {"semaforo": sem, "motivos": motivos, "tasa": tasa, "fallos": s.get("fallos"), "casos": n, "omitidos": len(omit), "timeouts": len(tmo),
            "fake": bool((s.get("meta") or {}).get("fake")), "reglas": disp, "flat": flat}


def flat_agregado(s: dict):
    for g, a in (s.get("agregado") or {}).items():
        for mk, st in (a.get("metricas") or {}).items():
            if isinstance(st, dict) and st.get("media") is not None:
                yield (f"{g}.{mk}", float(st["media"]))
                if st.get("p95") is not None:
                    yield (f"{g}.{mk}.p95", float(st["p95"]))


def reglas_disparadas(flat: dict) -> list[dict]:
    out = []
    for rid, rx, sentido, verde, ambar, msg, codigo in REGLAS:
        r = re.compile(rx, re.I)
        peor = None
        for k, v in flat.items():
            if not r.search(k):
                continue
            if sentido == "high_bad":
                nivel = ROJO if v > ambar else AMBAR if v > verde else VERDE
            else:
                nivel = ROJO if v < ambar else AMBAR if v < verde else VERDE
            if nivel != VERDE and (peor is None or PESO[nivel] > PESO[peor["nivel"]]):
                peor = {"regla": rid, "clave": k, "valor": v, "nivel": nivel, "mensaje": msg, "codigo": codigo, "umbral_verde": verde, "umbral_ambar": ambar}
        if peor:
            out.append(peor)
    return out


def mejoras(mods: dict, estados: dict) -> list[dict]:
    items = []
    for name, e in estados.items():
        m = mods.get(name)
        if not m:
            continue
        for r in e.get("reglas", []):
            items.append({"prioridad": PESO[r["nivel"]] * 10 + 5, "modulo": name, "que": f"{r['mensaje']} ({r['clave']} = {r['valor']:.4g}; verde ≤/≥ {r['umbral_verde']}, ámbar {r['umbral_ambar']})",
                          "codigo": r["codigo"], "nivel": r["nivel"]})
        for h in (m["summary"].get("hallazgos") or []):
            if h.get("nivel") in ("alarma", "aviso"):
                items.append({"prioridad": (30 if h["nivel"] == "alarma" else 20) + 3, "modulo": name, "que": h["texto"],
                              "codigo": _codigo_texto(h["texto"], name), "nivel": ROJO if h["nivel"] == "alarma" else AMBAR})
        fall = [c for c in m["casos"] if c.get("ok") is False]
        if fall:
            peso = 30 if (e["semaforo"] == ROJO) else 20
            ej = "; ".join(f"{c.get('case_id')}: {str(c.get('detail') or '')[:70]}" for c in fall[:3])
            items.append({"prioridad": peso + min(len(fall), 9) / 10 + 1, "modulo": name, "que": f"{len(fall)} casos fallidos — {ej}",
                          "codigo": _codigo_texto(ej, name), "nivel": ROJO if e["semaforo"] == ROJO else AMBAR})
    vistos, out = set(), []
    for it in sorted(items, key=lambda x: -x["prioridad"]):
        k = (it["modulo"], it["que"][:80])
        if k not in vistos:
            vistos.add(k)
            out.append(it)
    return out


def _codigo_texto(texto: str, modulo: str) -> str:
    for rx, cod in FALLO_A_CODIGO:
        if re.search(rx, texto, re.I):
            return cod
    return CODIGO_POR_MODULO.get(modulo, "—")


def solapan(a, b) -> bool:
    return not (a[1] < b[0] or b[1] < a[0])


def comparar(act: dict, base: dict) -> list[dict]:
    """Deltas por módulo/grupo: tasa de éxito (Wilson95) y métricas (IC95 de la media). significativo = IC95 NO solapados."""
    out = []
    for name, m in act["mods"].items():
        b = base["mods"].get(name)
        if not b:
            continue
        ag_a, ag_b = m["summary"].get("agregado") or {}, b["summary"].get("agregado") or {}
        for g, a in ag_a.items():
            bb = ag_b.get(g)
            if not bb:
                continue
            if a.get("tasa_ok") is not None and bb.get("tasa_ok") is not None and a.get("wilson95") and bb.get("wilson95"):
                out.append({"modulo": name, "grupo": g, "metrica": "tasa_ok", "antes": bb["tasa_ok"], "despues": a["tasa_ok"], "delta": a["tasa_ok"] - bb["tasa_ok"],
                            "significativo": not solapan(a["wilson95"], bb["wilson95"]), "mejora": a["tasa_ok"] > bb["tasa_ok"]})
            for mk, sa in (a.get("metricas") or {}).items():
                sb = (bb.get("metricas") or {}).get(mk)
                if not sb or sa.get("media") is None or sb.get("media") is None:
                    continue
                sig = bool(sa.get("ic95") and sb.get("ic95") and not solapan(sa["ic95"], sb["ic95"]))
                d = sa["media"] - sb["media"]
                out.append({"modulo": name, "grupo": g, "metrica": mk, "antes": sb["media"], "despues": sa["media"], "delta": d, "significativo": sig,
                            "mejora": None})
        fa, fb = flatten({k: v for k, v in m["summary"].items() if k not in ("meta", "agregado", "hallazgos")}), \
            flatten({k: v for k, v in b["summary"].items() if k not in ("meta", "agregado", "hallazgos")})
        for k in sorted(set(fa) & set(fb)):
            if abs(fa[k] - fb[k]) > 1e-12 and k.count(".") <= 2:
                out.append({"modulo": name, "grupo": "resumen", "metrica": k, "antes": fb[k], "despues": fa[k], "delta": fa[k] - fb[k], "significativo": None, "mejora": None})
    return out


def no_medido(act: dict) -> list[dict]:
    out = []
    est = (act["estado"].get("modulos") or {})
    for area, mods in AREAS.items():
        for n in mods:
            if n not in act["mods"]:
                st = est.get(n) or {}
                out.append({"modulo": n, "area": area, "motivo": st.get("motivo") or ("no hay resultados (no se ejecutó o el módulo aún no existe)")})
    for n, m in act["mods"].items():
        for c in m["casos"]:
            if c.get("ok") is None and "OMITIDO" in str(c.get("detail") or c.get("detalle") or ""):
                out.append({"modulo": n, "area": "caso", "motivo": f"{c.get('case_id')}: {str(c.get('detail') or '')[:160]}"})
        tmo = [c for c in m["casos"] if _es_timeout(c)]
        if tmo:
            out.append({"modulo": n, "area": "timeout", "motivo": f"{len(tmo)} casos terminaron por TIMEOUT (p. ej. {tmo[0].get('case_id')}); no se sabe si habrían salido bien"})
        if (m["summary"].get("meta") or {}).get("fake"):
            out.append({"modulo": n, "area": "datos", "motivo": "ejecutado con --fake: sirve para validar el kit, NO son mediciones reales del modelo"})
    return out


def analizar(d: Path, baseline: Path | None = None) -> dict:
    act = leer_dir(d)
    estados = {}
    for area, mods in AREAS.items():
        for n in mods:
            estados[n] = estado_modulo(n, act["mods"].get(n), act["estado"])
    for n, m in act["mods"].items():                          # módulos no listados en AREAS
        if n not in estados:
            estados[n] = estado_modulo(n, m, act["estado"])
    areas = {}
    for area, mods in AREAS.items():
        mm = [n for n in mods if n in estados]
        sems = [estados[n]["semaforo"] for n in mm]
        medidos = [s for s in sems if s != GRIS]
        sem = GRIS if not medidos else max(medidos, key=lambda s: PESO[s])
        areas[area] = {"semaforo": sem, "modulos": mm}
    extra = [n for n in estados if n not in sum(AREAS.values(), [])]
    if extra:
        areas["Otros"] = {"semaforo": max((estados[n]["semaforo"] for n in extra), key=lambda s: PESO[s]), "modulos": extra}
    meta = next((m["summary"].get("meta") for m in act["mods"].values() if m["summary"].get("meta")), {})
    rep = {"generado": datetime.now().isoformat(timespec="seconds"), "carpeta": d.name, "meta": meta, "areas": areas,
           "modulos": {n: {k: v for k, v in e.items() if k not in ("flat",)} for n, e in estados.items()},
           "mejoras": mejoras(act["mods"], estados), "no_medido": no_medido(act), "run_all": act["estado"].get("modulos", {})}
    if baseline is not None and baseline.is_dir():
        base = leer_dir(baseline)
        rep["baseline"] = {"carpeta": baseline.name, "comparacion": comparar(act, base)}
    return rep


def a_markdown(r: dict) -> str:
    m = r["meta"] or {}
    L = ["# Informe de pruebas reales — Andromeda Lite 1.2 beta", "",
         f"- Generado: {r['generado']} · carpeta `{r['carpeta']}`",
         f"- Equipo: {m.get('so', '—')} · {m.get('cpu', '—')} · RAM {m.get('ram_gb', '—')} GB · Ollama {m.get('ollama_version') or '—'} · git {m.get('git_sha', '—')}"]
    if m.get("modelos"):
        L.append("- Modelos: " + ", ".join(str(x.get("name")) for x in m["modelos"]))
    fakes = [n for n, e in r["modulos"].items() if e.get("fake")]
    if fakes:
        L += ["", f"> **Atención:** {len(fakes)} módulo(s) se ejecutaron con `--fake` ({', '.join(fakes)}): validan el kit, **no** miden tu modelo."]
    L += ["", "## 1. Semáforo por área", "", "| Área | Estado | Módulos (estado) |", "|---|---|---|"]
    for area, a in r["areas"].items():
        mods = ", ".join(f"{n} {ICON[r['modulos'][n]['semaforo']]}" for n in a["modulos"])
        L.append(f"| {area} | {ICON[a['semaforo']]} {a['semaforo']} | {mods} |")
    L += ["", "Umbrales: verde = éxito ≥ 95 % y sin alarmas · ámbar = 80–95 % o avisos/reglas de métrica ámbar · rojo = < 80 %, alarma o regla de métrica roja · "
          "sin medir = sin resultados. Reglas de métrica: tabla en `docs/pruebas-reales/README.md` §4.", "",
          "### Detalle por módulo", "", "| Módulo | Estado | Éxito | Casos | Motivos |", "|---|---|---|---|---|"]
    for n, e in r["modulos"].items():
        t = f"{e['tasa']*100:.0f} %" if e.get("tasa") is not None else "—"
        L.append(f"| {n} | {ICON[e['semaforo']]} {e['semaforo']} | {t} | {e.get('casos') if e.get('casos') is not None else '—'} | {'; '.join(e['motivos'])[:220].replace('|', '/')} |")
    L += ["", "## 2. Mejoras concretas, por prioridad", ""]
    if r["mejoras"]:
        L += ["| # | Nivel | Módulo | Qué se observó | Código a tocar |", "|---|---|---|---|---|"]
        for i, it in enumerate(r["mejoras"][:40], 1):
            L.append(f"| {i} | {ICON[it['nivel']]} | {it['modulo']} | {it['que'][:260].replace('|', '/')} | {it['codigo']} |")
    else:
        L.append("Sin mejoras derivadas de las reglas actuales (o sin datos suficientes).")
    L += ["", "## 3. Comparación con la ejecución anterior", ""]
    b = r.get("baseline")
    if not b:
        L.append("Sin `--baseline`. Para comparar antes/después de un cambio: `python -m scripts.real.analyze NUEVA --baseline ANTERIOR`.")
    else:
        sig = [c for c in b["comparacion"] if c["significativo"]]
        L += [f"Baseline: `{b['baseline'] if 'baseline' in b else b['carpeta']}`. «Significativo» = IC95 no solapados (tasas: Wilson; métricas: IC95 de la media). "
              f"{len(sig)} cambios significativos de {len(b['comparacion'])} comparados.", "",
              "| Módulo | Grupo | Métrica | Antes | Después | Δ | Significativo |", "|---|---|---|---|---|---|---|"]
        for c in sorted(b["comparacion"], key=lambda c: (not c["significativo"], c["modulo"]))[:80]:
            sg = "sí" if c["significativo"] else ("ruido" if c["significativo"] is False else "—")
            if c.get("mejora") is not None and c["significativo"]:
                sg += " (mejora)" if c["mejora"] else " (empeora)"
            L.append(f"| {c['modulo']} | {c['grupo']} | {c['metrica']} | {c['antes']:.4g} | {c['despues']:.4g} | {c['delta']:+.4g} | {sg} |")
    L += ["", "## 4. Qué NO se pudo medir y por qué", ""]
    if r["no_medido"]:
        L += ["| Módulo | Ámbito | Motivo |", "|---|---|---|"] + [f"| {x['modulo']} | {x['area']} | {x['motivo'][:200].replace('|', '/')} |" for x in r["no_medido"][:80]]
    else:
        L.append("Todo lo previsto se midió.")
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="analyze", description=__doc__.splitlines()[0])
    ap.add_argument("dir")
    ap.add_argument("--baseline")
    ap.add_argument("--out", help="dónde escribir REPORT.* (def.: la propia carpeta)")
    a = ap.parse_args(argv)
    d = Path(a.dir)
    if not d.is_dir():
        print(f"[analyze] no existe {d}", file=sys.stderr)
        return 2
    rep = analizar(d, Path(a.baseline) if a.baseline else None)
    out = Path(a.out) if a.out else d
    out.mkdir(parents=True, exist_ok=True)
    (out / "REPORT.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (out / "REPORT.md").write_text(a_markdown(rep), encoding="utf-8")
    sem = {a_: v["semaforo"] for a_, v in rep["areas"].items()}
    print(f"[analyze] {out / 'REPORT.md'} · " + " · ".join(f"{k}: {v}" for k, v in sem.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
