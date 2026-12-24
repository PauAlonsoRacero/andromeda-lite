"""uso_real.py — «caja negra» del uso real: qué tal van los modelos en las tareas REALES del usuario, solo con metadatos.

Lee `agent_spans.db` (ya existente: un registro por turno del agente con sus pasos: tiempos, nombre de herramienta, ok/denegado, tokens).
NUNCA hay contenido: ni mensajes, ni argumentos, ni resultados, ni rutas. En incógnito no se guarda nada (lo decide el EventBus).
Solo lectura: no crea ni migra la base. Sin datos devuelve un resumen vacío.

Sirve para contrastar la auditoría (tareas escritas a mano, una pasada) con lo que pasa de verdad: un modelo «nativo» que en uso real
falla el 30 % de las herramientas es una señal que la auditoría no vio. Los percentiles con menos de MIN_N muestras son orientativos.
"""
from __future__ import annotations

import sqlite3
import statistics
import time
from pathlib import Path

from app.data.db import open_read_only

MIN_TURNOS = 10          # por debajo no se emiten hallazgos por turnos
MIN_LLAMADAS = 20        # por debajo no se emiten hallazgos por herramientas
UMBRAL = {"herr_fallidas": 0.20, "llm_fallidas": 0.10, "cancelados": 0.25, "pared_p95_s": 60.0}


def _pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, max(0, int(round(p * (len(xs) - 1)))))], 2)


def _ro(path: Path) -> sqlite3.Connection | None:
    if not Path(path).exists():
        return None
    c = open_read_only(path)
    c.row_factory = sqlite3.Row
    return c


def resumen(db: Path | str, desde_ts: float | None = None, modelo: str | None = None) -> dict:
    """Agregado por modelo desde `desde_ts` (epoch). Solo metadatos."""
    vacio = {"desde_ts": desde_ts, "turnos": 0, "modelos": {}}
    try:
        c = _ro(Path(db))
        if c is None:
            return vacio
    except sqlite3.Error:
        return vacio
    try:
        q = "SELECT id, ts, model, rounds, total_ms, cancelled FROM agent_runs WHERE ts >= ?"
        args: list = [desde_ts or 0.0]
        if modelo:
            q += " AND model = ?"
            args.append(modelo)
        runs = {r["id"]: dict(r) for r in c.execute(q, args)}
        spans: dict[int, list[sqlite3.Row]] = {}
        if runs:
            ids = list(runs)
            for i in range(0, len(ids), 500):
                lote = ids[i:i + 500]
                for s in c.execute("SELECT run_id, kind, name, ms, ok, denied, tokens_in, tokens_out FROM agent_spans "      # nosec B608 — solo marcadores «?», los ids van parametrizados
                                   f"WHERE run_id IN ({','.join('?' * len(lote))})", lote):
                    spans.setdefault(s["run_id"], []).append(s)
    except sqlite3.Error:
        return vacio
    finally:
        c.close()

    por: dict[str, dict] = {}
    for rid, r in runs.items():
        m = por.setdefault(r["model"] or "(sin modelo)", {"pared": [], "rondas": [], "cancelados": 0, "turnos": 0, "herr": 0, "herr_fallidas": 0,
                                                          "herr_denegadas": 0, "llm": 0, "llm_fallidas": 0, "tin": 0, "tout": 0, "ms_gen": 0.0,
                                                          "herr_nombres": {}, "primer": r["ts"], "ultimo": r["ts"]})
        m["turnos"] += 1
        m["cancelados"] += int(bool(r["cancelled"]))
        m["pared"].append(float(r["total_ms"] or 0) / 1000.0)
        m["rondas"].append(int(r["rounds"] or 0))
        m["primer"], m["ultimo"] = min(m["primer"], r["ts"]), max(m["ultimo"], r["ts"])
        for s in spans.get(rid, []):
            if s["kind"] == "tool":
                m["herr"] += 1
                if s["denied"]:
                    m["herr_denegadas"] += 1
                elif not s["ok"]:
                    m["herr_fallidas"] += 1
                    m["herr_nombres"][s["name"]] = m["herr_nombres"].get(s["name"], 0) + 1
            else:
                m["llm"] += 1
                m["llm_fallidas"] += int(not s["ok"])
                if s["tokens_out"]:
                    m["tout"] += int(s["tokens_out"])
                    m["ms_gen"] += float(s["ms"] or 0)
                m["tin"] += int(s["tokens_in"] or 0)

    out = {}
    for nombre, m in por.items():
        evaluadas = m["herr"] - m["herr_denegadas"]
        out[nombre] = {
            "turnos": m["turnos"], "cancelados": m["cancelados"], "cancelados_pct": round(m["cancelados"] / m["turnos"], 3),
            "rondas_media": round(statistics.fmean(m["rondas"]), 2), "pared_s_p50": _pct(m["pared"], 0.5), "pared_s_p95": _pct(m["pared"], 0.95),
            "llamadas_herramienta": m["herr"], "herr_fallidas": m["herr_fallidas"], "herr_denegadas": m["herr_denegadas"],
            "herr_fallidas_pct": round(m["herr_fallidas"] / evaluadas, 3) if evaluadas > 0 else None,
            "herr_con_fallos": dict(sorted(m["herr_nombres"].items(), key=lambda kv: -kv[1])[:5]),
            "llamadas_modelo": m["llm"], "llm_fallidas_pct": round(m["llm_fallidas"] / m["llm"], 3) if m["llm"] else None,
            "tokens_prompt": m["tin"], "tokens_gen": m["tout"],
            "tok_s_gen": round(m["tout"] / (m["ms_gen"] / 1000.0), 1) if m["ms_gen"] > 0 else None,
            "desde_ts": m["primer"], "hasta_ts": m["ultimo"],
        }
    return {"desde_ts": desde_ts, "turnos": len(runs), "modelos": out}


def hallazgos(res: dict, nativos: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """Señales a mirar (umbrales fijos, no veredictos). `nativos` = modelos con etiqueta «nativo» para marcar el contraste con la auditoría."""
    h = []
    for mod, m in res.get("modelos", {}).items():
        etiqueta = " (nativo en la auditoría)" if mod in nativos else ""
        f = m["herr_fallidas_pct"]
        if f is not None and m["llamadas_herramienta"] - m["herr_denegadas"] >= MIN_LLAMADAS and f > UMBRAL["herr_fallidas"]:
            top = ", ".join(f"{k} ×{v}" for k, v in m["herr_con_fallos"].items())
            h.append({"sev": "alta" if mod in nativos else "media", "modelo": mod,
                      "hallazgo": f"Falla {f:.0%} de las herramientas en uso real{etiqueta}.", "evidencia": f"{m['herr_fallidas']} de {m['llamadas_herramienta']} · {top}"})
        if m["turnos"] >= MIN_TURNOS:
            if m["cancelados_pct"] > UMBRAL["cancelados"]:
                h.append({"sev": "media", "modelo": mod, "hallazgo": f"Se cancela {m['cancelados_pct']:.0%} de los turnos{etiqueta}.", "evidencia": f"{m['cancelados']} de {m['turnos']}"})
            if m["llm_fallidas_pct"] is not None and m["llm_fallidas_pct"] > UMBRAL["llm_fallidas"]:
                h.append({"sev": "media", "modelo": mod, "hallazgo": f"Errores en {m['llm_fallidas_pct']:.0%} de las llamadas al modelo{etiqueta}.", "evidencia": f"{m['llamadas_modelo']} llamadas"})
            if m["pared_s_p95"] and m["pared_s_p95"] > UMBRAL["pared_p95_s"]:
                h.append({"sev": "baja", "modelo": mod, "hallazgo": f"El 5 % más lento de los turnos tarda más de {UMBRAL['pared_p95_s']:.0f} s{etiqueta}.", "evidencia": f"p95 {m['pared_s_p95']} s · p50 {m['pared_s_p50']} s"})
    orden = {"alta": 0, "media": 1, "baja": 2}
    return sorted(h, key=lambda x: orden[x["sev"]])


def tabla_md(res: dict, nativos: set[str] | frozenset[str] = frozenset()) -> str:
    if not res.get("modelos"):
        return "Sin turnos del agente registrados en este periodo (en incógnito no se guarda nada)."
    f = lambda v, s="": "—" if v is None else f"{v}{s}"  # noqa: E731
    pc = lambda v: "—" if v is None else f"{v:.0%}"  # noqa: E731
    L = ["| modelo | turnos | cancelados | pared p50 / p95 s | rondas | herramientas | fallidas | denegadas | tok/s gen | errores modelo |", "|---|---|---|---|---|---|---|---|---|---|"]
    for mod, m in sorted(res["modelos"].items(), key=lambda kv: -kv[1]["turnos"]):
        L.append(f"| {mod}{' ★' if mod in nativos else ''} | {m['turnos']} | {pc(m['cancelados_pct'])} | {f(m['pared_s_p50'])} / {f(m['pared_s_p95'])} | {m['rondas_media']} | "
                 f"{m['llamadas_herramienta']} | {pc(m['herr_fallidas_pct'])} | {m['herr_denegadas']} | {f(m['tok_s_gen'])} | {pc(m['llm_fallidas_pct'])} |")
    hs = hallazgos(res, nativos)
    if hs:
        L += ["", "| sev | modelo | hallazgo | evidencia |", "|---|---|---|---|"] + [f"| {x['sev']} | {x['modelo']} | {x['hallazgo']} | {x['evidencia']} |" for x in hs]
    L += ["", "> Solo metadatos (tiempos, nombres de herramienta, recuentos); nunca contenido. Tareas reales, sin control: no son comparables entre modelos con usos distintos."]
    return "\n".join(L)


def desde_dias(dias: float) -> float:
    return time.time() - dias * 86400.0
