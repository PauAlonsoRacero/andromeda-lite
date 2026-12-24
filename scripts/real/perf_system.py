"""scripts/real/perf_system.py — rendimiento del sistema completo con la app REAL (uvicorn) y datos temporales.

    python -m scripts.real.perf_system --profile quick [--fake] [--out DIR] [--minutes 1] [--turns 60] [--route-n 30]

Mide: arranque en frío/caliente (ms hasta /api/health y hasta la UI), memoria y CPU en reposo, latencia de ~50 rutas (p50/p95/p99),
carga concurrente (1/8/32 clientes), fugas tras N turnos del agente, tamaño de BD y datos, tiempo de doctor/índice de código/installed_cost,
y lo compara con config/perf_budgets.json (los presupuestos solo son comparables en el mismo hardware: si difiere, se informa sin fallar).
Con --fake el modelo es el servidor falso (rt.start_fake); sin --fake usa Ollama real en --base-url (por defecto 127.0.0.1:11434).
"""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import threading
import time
from pathlib import Path

from . import rt
from ._r4 import REPO, App, Client, dir_size, ollama_url_of, pct

MODULE = {"name": "perf_system", "profiles": ["quick", "full"], "needs": [], "est_minutes": {"quick": 4, "full": 80},
          "help": "Rendimiento de la app completa: arranque, reposo, latencias de rutas, concurrencia, fugas, tamaños y presupuestos."}

BUDGETS = REPO / "config" / "perf_budgets.json"

RUTAS = [
    "/api/health", "/api/health/instance", "/api/uistate", "/api/edition", "/api/models", "/api/models/active", "/api/chats", "/api/projects",
    "/api/settings/language", "/api/health/setup", "/api/plugins/styles", "/api/commands", "/api/inference/health", "/api/chat/prompts",
    "/api/personas", "/api/skills", "/api/models/pulls", "/api/agent/jobs", "/api/next-step/prefs", "/api/files/root", "/api/files/list",
    "/api/files/storage", "/api/memory/stats", "/api/memory/list", "/api/memory/blocks", "/api/memory/files", "/api/memory/profile",
    "/api/rag/documents", "/api/rag/stats", "/api/mlops/summary", "/api/mlops/runs", "/api/mlops/models-used", "/api/mlops/percentiles",
    "/api/metrics/agent/runs", "/api/metrics/quality", "/api/traces?limit=25", "/api/models/catalog", "/api/models/recommend",
    "/api/models/ollama", "/api/security/settings", "/api/security/overview", "/api/settings/keep-alive", "/api/network/status",
    "/api/storage/report", "/api/auth/profile", "/api/diagnostics", "/api/diagnostics/events", "/api/components", "/api/system/info",
    "/api/installed", "/api/code-index/status",
]


def _theil_sen(ys: list[float]) -> float:
    """Pendiente de Theil–Sen por muestra (mediana de las pendientes de todos los pares)."""
    sl = [(ys[j] - ys[i]) / (j - i) for i in range(len(ys)) for j in range(i + 1, len(ys))]
    return statistics.median(sl) if sl else 0.0


def analiza_fuga(rss: list[float], turns: int) -> dict:
    """Serie de RSS (MB, ~20 muestras) → pendiente robusta tras calentamiento. Con <200 turnos el resultado es PROVISIONAL (no distingue fuga de
    llenado de cachés): la clave de métrica cambia para que la regla de umbral de analyze.py no lo ponga en rojo; solo avisa si crece sin estabilizarse."""
    xs = rss[len(rss) // 4:]                                # se descarta el primer cuarto (calentamiento)
    paso = max(1, turns // 20)                              # turnos entre muestras
    pend, crec, meseta = None, None, None
    if len(xs) > 3:
        pend = round(_theil_sen(xs) / paso * 100, 2)        # mediana de pendientes por pares: un pico o un GC final no la cambian
        crec = round(xs[-1] - xs[0], 1)
        t3 = max(1, len(xs) // 3)
        g_med, g_fin = xs[len(xs) - 2 * t3] - xs[0], max(xs[-t3:]) - xs[len(xs) - t3]   # crecimiento del tramo medio vs último tercio (máx.: un GC final no cuenta como meseta)
        meseta = bool(g_med > 5 and g_fin < 0.25 * g_med)
    largo = turns >= 200
    clave = "pendiente_mb_por_100_turnos" if (largo or pend is None) else "pendiente_prov_mb_por_100_turnos"
    aviso = None
    if pend is not None and not largo and pend > 5 and (crec or 0) >= 10 and not meseta:
        aviso = (f"la RSS crece {crec} MB tras el calentamiento en {turns} turnos (~{pend} MB/100 turnos) y no se estabiliza; con <200 turnos no se "
                 "distingue fuga de llenado de cachés → repetir con `--turns 300` (full usa 500) antes de tocar código")
    return {"pendiente": pend, "crecimiento": crec, "meseta": meseta, "largo": largo, "clave": clave, "aviso": aviso}


def _hallazgos(r: dict) -> list[tuple[str, str]]:
    """Mejoras concretas a partir de las cifras (las reglas de umbral viven en analyze.py; aquí solo lo evidente)."""
    out = []
    if r.get("_aviso_fuga_provisional"):
        out.append(("aviso", "fuga PROBABLE (provisional): " + r["_aviso_fuga_provisional"]))
    if (r.get("fugas_mb_por_100_turnos") or 0) > 5 and (r.get("turnos") or 0) >= 200:
        out.append(("alarma", f"fuga de memoria: +{r['fugas_mb_por_100_turnos']} MB/100 turnos → perf_reposo_fugas.py con tracemalloc; revisar backend/app/routes/agent.py (jobs retenidos)"))
    if (r.get("reposo_cpu_pct") or 0) > 3:
        out.append(("aviso", f"CPU en reposo {r['reposo_cpu_pct']} % → hilos/tareas periódicas que despiertan (backend/app/__init__.py lifespan)"))
    for x in (r.get("rutas_mas_lentas") or [])[:3]:
        if (x.get("p95_ms") or 0) > 250:
            out.append(("aviso", f"ruta lenta {x['ruta']} p95 {x['p95_ms']} ms → perfilar su handler en backend/app/routes/"))
    if r.get("presupuestos_excedidos") and r.get("presupuestos", {}).get("mismo_hardware"):
        out.append(("alarma", "presupuestos de config/perf_budgets.json excedidos: " + ", ".join(r["presupuestos"]["excedidos"][:6])))
    return out


def _fase(run, nombre: str, fn, tags=None):
    """Ejecuta una fase; una excepción es un caso fallido (no tumba el resto)."""
    t0 = time.perf_counter()
    try:
        ok, metrics, detail = fn()
    except Exception as exc:                                 # noqa: BLE001
        ok, metrics, detail = False, {}, f"excepción: {type(exc).__name__}: {exc}"
    metrics = {**metrics, "fase_s": round(time.perf_counter() - t0, 2)}
    run.case(nombre, ok=ok, metrics=metrics, detail=detail, tags=tags or ["perf"])
    return ok, metrics


def arranques(url: str, n: int):
    """n arranques: el primero cuenta como «frío» (caché de bytecode/disco sin calentar por esta ejecución), el resto «caliente»."""
    res = []
    for i in range(n):
        app = App(url)
        try:
            r = app.start(120)
            r["rss_mb"] = app.rss_mb()
            res.append(r)
        finally:
            app.cleanup()
    return res


def turno(c: Client, model: str, i: int, limite: float = 60.0, *, independent: bool = False) -> tuple[bool, float]:
    t0 = time.perf_counter()
    prompt = f"turno {i}: resume en una frase"
    if independent:
        prompt = "Sin usar herramientas, " + prompt
    st, j = c.json("POST", "/api/agent/jobs", {"messages": [{"role": "user", "content": prompt}],
                                               "model": model, "conv_id": f"perf-read-{i}" if independent else "perf"})
    if st >= 400 or not isinstance(j, dict) or "job_id" not in j:
        return False, (time.perf_counter() - t0) * 1e3
    jid = j["job_id"]
    while time.perf_counter() - t0 < limite:
        st, s = c.json("GET", f"/api/agent/jobs/{jid}")
        if isinstance(s, dict) and s.get("status") in ("done", "error", "cancelled"):
            return s["status"] == "done", (time.perf_counter() - t0) * 1e3
        time.sleep(0.02)
    return False, limite * 1e3


def _modelo(app: App, preferido: str | None) -> str:
    if preferido:
        return preferido
    st, j = app.client().json("GET", "/api/models")
    for m in (j.get("models") if isinstance(j, dict) else j) or []:
        n = m.get("name") if isinstance(m, dict) else m
        if isinstance(n, str):
            return n
    return "qwen3:8b"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="perf_system", description=__doc__.splitlines()[0])
    rt.add_common_args(ap)
    ap.add_argument("--minutes", type=float, help="reposo (por defecto 1 en quick, 60 en full)")
    ap.add_argument("--turns", type=int, help="turnos para fugas (60 quick / 500 full)")
    ap.add_argument("--route-n", type=int, help="repeticiones por ruta (30 quick / 200 full)")
    ap.add_argument("--starts", type=int, help="arranques medidos (3 quick / 5 full)")
    a = ap.parse_args(argv)
    full = getattr(a, "profile", "quick") == "full"
    minutes = a.minutes if a.minutes is not None else (60.0 if full else 1.0)
    turns = a.turns or (500 if full else 60)
    rn = a.route_n or (200 if full else 30)
    starts = a.starts or (5 if full else 3)

    run = rt.Run(MODULE["name"], a.out, a.fake, seed=a.seed)
    run.__enter__()
    run.meta()
    fake_stop = None
    app = None
    resumen_ref: dict = {}
    try:
        if a.fake:
            fake = rt.start_fake()                       # (base_url, stop)
            url = ollama_url_of(fake)
            fake_stop = fake[1] if isinstance(fake, tuple) and len(fake) > 1 else None
        else:
            url = getattr(a, "base_url", None) or "http://127.0.0.1:11434"
        resumen = resumen_ref
        resumen.update({"perfil": "full" if full else "quick", "so": platform.platform(), "cpu": platform.machine(), "fake": bool(a.fake)})

        # 1. arranques
        def f_arr():
            r = arranques(url, starts)
            h = [x["health_ms"] for x in r]
            u = [x["ui_ms"] for x in r]
            m = {"frio_health_ms": round(h[0]), "frio_ui_ms": round(u[0]),
                 "caliente_health_ms": round(statistics.median(h[1:])) if len(h) > 1 else None,
                 "caliente_ui_ms": round(statistics.median(u[1:])) if len(u) > 1 else None,
                 "rss_arranque_mb": round(statistics.median([x["rss_mb"] or 0 for x in r]), 1)}
            resumen.update(m)
            resumen["arranque_ms"] = m["caliente_ui_ms"] or m["frio_ui_ms"]
            return True, m, f"{len(r)} arranques"
        _fase(run, "arranque", f_arr, ["perf", "arranque"])

        app = App(url)
        app.start(120)
        c = app.client()
        modelo = _modelo(app, (a.models.split(",")[0] if getattr(a, "models", None) else None))
        resumen["modelo"] = modelo

        # 2. reposo
        def f_reposo():
            time.sleep(2)
            r0, c0, t0 = app.rss_mb(), app.cpu_times(), time.time()
            muestras = []
            fin = t0 + minutes * 60
            while time.time() < fin:
                time.sleep(min(10.0, max(0.5, fin - time.time())))
                muestras.append(app.rss_mb() or 0)
            dt = max(time.time() - t0, 1e-6)
            cpu = ((app.cpu_times() or 0) - (c0 or 0)) / dt * 100
            m = {"minutos": minutes, "rss_inicial_mb": round(r0 or 0, 1), "rss_final_mb": round(muestras[-1], 1) if muestras else None,
                 "rss_max_mb": round(max(muestras), 1) if muestras else None, "cpu_pct": round(cpu, 2)}
            resumen["reposo_mem_mb"] = m["rss_final_mb"]
            resumen["reposo_cpu_pct"] = m["cpu_pct"]
            return True, m, "reposo con la UI sin abrir"
        _fase(run, "reposo", f_reposo, ["perf", "reposo"])

        # 3. rutas
        rutas: dict = {}

        def f_rutas():
            malas = []
            for r in RUTAS:
                lat, cod = [], {}
                for _ in range(rn):
                    st, ms, _, _ = c.get(r)
                    cod[st] = cod.get(st, 0) + 1
                    lat.append(ms)
                top = max(cod, key=cod.get)
                rutas[r] = {"p50_ms": pct(lat, 50), "p95_ms": pct(lat, 95), "p99_ms": pct(lat, 99), "codigo": top, "n": rn}
                if top >= 500 or top == 0:
                    malas.append(f"{r}→{top}")
            ordenadas = sorted(rutas.items(), key=lambda kv: -(kv[1]["p95_ms"] or 0))
            resumen["rutas"] = rutas
            resumen["rutas_mas_lentas"] = [{"ruta": k, **v} for k, v in ordenadas[:8]]
            p95s = [v["p95_ms"] for v in rutas.values() if v["p95_ms"] is not None]
            m = {"rutas": len(rutas), "p95_mediana_ms": round(statistics.median(p95s), 2) if p95s else None,
                 "p95_max_ms": round(max(p95s), 2) if p95s else None, "rutas_5xx": len(malas)}
            resumen["ruta_p95_max_ms"] = m["p95_max_ms"]
            return not malas, m, ("rutas con 5xx/sin respuesta: " + ", ".join(malas[:10])) if malas else ""
        _fase(run, "rutas", f_rutas, ["perf", "rutas"])

        # 4. concurrencia (GET de lectura + turnos del agente)
        def f_conc():
            out = {}
            fallos: dict[str, int] = {}
            for k in (1, 8, 32):
                lat: list[float] = []
                err = [0]
                sin_ollama = [0]
                lock = threading.Lock()
                nreq = 40 if not full else 120

                def w():
                    cc = app.client()
                    for i in range(nreq):
                        ruta = RUTAS[i % 12]
                        st, ms, _, raw = cc.get(ruta)
                        # En modo de pruebas la app solo espera 0,25 s a Ollama (2,5 s en la real): con esta carga puede no llegar y
                        # /api/health lo dice con un 503 bien formado. No es un error del servidor: se cuenta aparte.
                        aparte = st == 503 and ruta == "/api/health" and b'"reachable": false' in raw.replace(b'":false', b'": false')
                        with lock:
                            lat.append(ms)
                            sin_ollama[0] += aparte
                            if not aparte and (st == 0 or st >= 500):
                                err[0] += 1
                                fallos[f"{st} {ruta}"] = fallos.get(f"{st} {ruta}", 0) + 1
                    cc.close()
                t0 = time.perf_counter()
                ths = [threading.Thread(target=w) for _ in range(k)]
                [t.start() for t in ths]
                [t.join() for t in ths]
                dt = time.perf_counter() - t0
                out[f"c{k}"] = {"rps": round(len(lat) / dt, 1), "p50_ms": pct(lat, 50), "p95_ms": pct(lat, 95), "p99_ms": pct(lat, 99), "errores": err[0],
                               "ollama_sin_respuesta": sin_ollama[0]}
            # turnos concurrentes
            res = []
            def read_turn(i):
                cc = app.client()
                try:
                    res.append(turno(cc, modelo, i, independent=True))
                finally:
                    cc.close()
            ths = [threading.Thread(target=read_turn, args=(i,)) for i in range(8)]
            t0 = time.perf_counter()
            [t.start() for t in ths]
            [t.join() for t in ths]
            out["turnos_8_paralelos"] = {"ok": sum(1 for x in res if x[0]), "total": len(res), "p95_ms": pct([x[1] for x in res], 95),
                                         "pared_s": round(time.perf_counter() - t0, 2)}
            resumen["concurrencia"] = out
            errs = sum(v.get("errores", 0) for v in out.values() if isinstance(v, dict))
            complete = out["turnos_8_paralelos"]["ok"] == 8
            return errs == 0 and complete, {"rps_c32": out["c32"]["rps"], "p95_c32_ms": out["c32"]["p95_ms"], "errores": errs,
                               "turnos_par_ok": out["turnos_8_paralelos"]["ok"]}, (f"peticiones con error: {fallos}" if fallos else "") if complete else "Faltan turnos independientes"
        _fase(run, "concurrencia", f_conc, ["perf", "carga"])

        # 5. Latencia hasta el final de cada turno y fugas
        def f_fugas():
            lat, oks, rss = [], 0, []
            cc = app.client()
            for i in range(turns):
                ok, ms = turno(cc, modelo, i)
                oks += ok
                lat.append(ms)
                if i % max(1, turns // 20) == 0:
                    rss.append(round(app.rss_mb() or 0, 1))
            cc.close()
            fg = analiza_fuga(rss, turns)
            pend, crec, meseta, clave = fg["pendiente"], fg["crecimiento"], fg["meseta"], fg["clave"]
            m = {"turnos": turns, "ok": oks, "turno_p50_ms": pct(lat, 50), "turno_p95_ms": pct(lat, 95), "rss_serie_mb": rss,
                 "rss_delta_mb": round(rss[-1] - rss[0], 1) if len(rss) > 1 else None, "crecimiento_postcalentamiento_mb": crec, "meseta": meseta, clave: pend}
            if fg["largo"] or pend is None:
                resumen["fugas_mb_por_100_turnos"] = pend if not meseta else 0.0
            else:
                resumen["fugas_provisional_mb_por_100_turnos"] = pend
                if fg["aviso"]:
                    resumen["_aviso_fuga_provisional"] = fg["aviso"]
            resumen["turnos"] = turns
            resumen["turno_p95_ms"] = m["turno_p95_ms"]
            return oks >= turns * 0.95, m, "" if oks >= turns * 0.95 else f"solo {oks}/{turns} turnos terminaron bien"
        _fase(run, "fugas_turnos", f_fugas, ["perf", "fugas"])

        # 6. tamaños
        def f_tam():
            m = {"datos_mb": round(dir_size(app.data_dir) / 2**20, 2)}
            dbs = {p.name: p.stat().st_size for p in app.data_dir.rglob("*") if p.suffix in (".db", ".sqlite", ".sqlite3", ".duckdb")}
            m["bases_de_datos"] = len(dbs)
            m["bd_total_mb"] = round(sum(dbs.values()) / 2**20, 3)
            m["bd_mayor"] = max(dbs, key=dbs.get) if dbs else None
            resumen["tamano_datos_mb"] = m["datos_mb"]
            return True, m, ""
        _fase(run, "tamanos", f_tam, ["perf", "disco"])

        # 7. doctor / índice de código / installed_cost
        def f_lentas():
            m = {}
            for nombre, ruta in (("doctor", "/api/diagnostics/doctor"), ("install_doctor", "/api/install/doctor"),
                                 ("installed_cost", "/api/installed"), ("indice_codigo_estado", "/api/code-index/status")):
                v = []
                st = 0
                for _ in range(3):
                    st, ms, _, _ = c.get(ruta)
                    v.append(ms)
                m[f"{nombre}_ms"] = pct(v, 50)
                m[f"{nombre}_http"] = st
            t0 = time.perf_counter()
            st, _, _, _ = c.post("/api/code-index/update", {})
            m["indice_codigo_update_ms"] = round((time.perf_counter() - t0) * 1e3, 1)
            m["indice_codigo_update_http"] = st
            resumen["doctor_ms"] = m["doctor_ms"]
            return True, m, "el índice de código es experimental: 404/«enabled false» sin ANDROMEDA_CODE_INDEX=1 es normal"
        _fase(run, "doctor_indice_instalado", f_lentas, ["perf"])

        # 8. presupuestos
        def f_pres():
            if not BUDGETS.is_file():
                return True, {}, "sin config/perf_budgets.json (omitido)"
            p = json.loads(BUDGETS.read_text("utf-8"))
            hw = p.get("hardware", {})
            mismo = hw.get("arquitectura") == platform.machine() and hw.get("so", hw.get("sistema")) in (None, platform.system())
            t = p.get("tiempos", {})
            comp, fallos = {}, []
            pares = [("arranque_ms", resumen.get("arranque_ms")), ("reposo_mem_mb", resumen.get("reposo_mem_mb")),
                     ("reposo_cpu_pct", resumen.get("reposo_cpu_pct")), ("turno_p95_ms", resumen.get("turno_p95_ms"))]
            for k, v in pares:
                if v is not None and k in t:
                    comp[k] = {"medido": v, "presupuesto": t[k], "excede": v > t[k]}
                    if v > t[k]:
                        fallos.append(k)
            for r, tope in (t.get("ruta_p95_ms") or {}).items():
                v = (rutas.get(r) or {}).get("p95_ms")
                if v is not None:
                    comp[f"ruta {r}"] = {"medido": v, "presupuesto": tope, "excede": v > tope}
                    if v > tope:
                        fallos.append(r)
            resumen["presupuestos"] = {"mismo_hardware": mismo, "comparaciones": comp, "excedidos": fallos}
            resumen["presupuestos_excedidos"] = len(fallos)
            # El presupuesto es de OTRO equipo: se informa pero no se falla (misma regla que qa08_rendimiento).
            return (not fallos) or not mismo, {"excedidos": len(fallos), "mismo_hardware": mismo}, \
                   ("presupuestos de otro hardware: informativo. Excedidos: " + ", ".join(fallos)) if fallos else ""
        _fase(run, "presupuestos", f_pres, ["perf", "presupuestos"])
        run.summary(resumen)
        return 0
    finally:
        if app:
            app.cleanup()
        if callable(fake_stop):
            try:
                fake_stop()
            except Exception:                                  # noqa: BLE001
                pass
        run.summary(resumen_ref)
        for sev, txt in _hallazgos(resumen_ref):
            run.finding(sev, txt)
        run.__exit__(None, None, None)


if __name__ == "__main__":
    sys.exit(main())
