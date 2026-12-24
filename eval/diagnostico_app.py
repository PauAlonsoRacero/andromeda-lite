#!/usr/bin/env python3
"""Diagnóstico global de la app (lote TELEMETRÍA): un único informe con arranque, memoria, latencia de TODAS las rutas GET seguras,
bundle del frontend, recursos del equipo durante el diagnóstico y la «Prueba» (selftest) existente.

No duplica nada: reutiliza
  · `scripts/qa08_rendimiento.py` → arranque real (uvicorn en carpeta temporal + Ollama falso), reposo (RSS/CPU), TTFT y bundle;
  · la lista de exclusión del barrido GET del selftest (`selftest_steps._SKIP_SWEEP`): solo rutas GET sin parámetros y sin efectos;
  · la «Prueba» (`POST /api/diagnostics/selftest`) y su informe (`/api/diagnostics/selftest/report`);
  · `eval.monitor` para CPU/RAM/energía del equipo mientras dura el diagnóstico.

Dos modos:
  · por defecto, EN PROCESO (TestClient) con una carpeta de datos TEMPORAL: no toca los datos reales. El selftest usa el Ollama de
    OLLAMA_HOST (o 127.0.0.1:11434) si responde; si no, sus pasos con modelo se omiten (no es un fallo).
  · `--url http://127.0.0.1:8000` (o si hay una app respondiendo ahí y se pasa `--usar-en-marcha`): mide la app EN MARCHA (con tus datos;
    solo GET seguras y la Prueba, que marca y borra lo que crea). Token: `--token` o ANDROMEDA_SESSION_TOKEN.

  python -m eval.diagnostico_app [--reps 5] [--selftest rapida|completa|no] [--sin-arranque] [--url URL] [--salida logs]
Salida: logs/diagnostico-<fecha-hora>.{md,json} (+ logs/diagnostico-<fecha-hora>-selftest.{md,json}).
"""
from __future__ import annotations

import argparse
import importlib.util
import inspect
import json
import os
import secrets
import statistics
import sys
import tempfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
for _p in (RAIZ, RAIZ / "backend"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from eval.monitor import Monitor, Sondas, percentil  # noqa: E402

LOGS = RAIZ / "logs"
SKIP_EXTRA = ("/download", "/pull", "/backup", "/export", "/updates/check")     # además de las del barrido del selftest: pueden ser largas o pesadas


def _qa08():
    spec = importlib.util.spec_from_file_location("qa08_rendimiento", RAIZ / "scripts" / "qa08_rendimiento.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)                      # type: ignore[union-attr]
    return mod


def rutas_seguras(openapi: dict) -> list[str]:
    """GET sin parámetros de ruta y fuera de la lista de exclusión del barrido del selftest."""
    try:
        from app.observability.selftest_steps import _SKIP_SWEEP
    except Exception:                                 # noqa: BLE001
        _SKIP_SWEEP = ("/selftest", "/openapi", "/docs", "/redoc", "shutdown", "restart", "quit", "logout", "/stream", "/sse")
    return sorted(p for p, m in (openapi.get("paths") or {}).items()
                  if "get" in m and "{" not in p and not any(s in p for s in (*_SKIP_SWEEP, *SKIP_EXTRA)))


def medir_rutas(get, rutas: list[str], reps: int = 5, log=print) -> dict:
    """`get(ruta) -> (status, bytes)`. Calienta una vez y mide `reps` veces cada ruta. Una ruta que falla se anota, no para."""
    out = {}
    for i, r in enumerate(rutas, 1):
        ms, codigo, tam, error = [], None, None, None
        try:
            get(r)
            for _ in range(max(1, reps)):
                t = time.perf_counter()
                codigo, tam = get(r)
                ms.append((time.perf_counter() - t) * 1000)
        except Exception as exc:                      # noqa: BLE001
            error = f"{type(exc).__name__}: {str(exc)[:120]}"
        out[r] = {"http": codigo, "bytes": tam, "p50_ms": percentil(ms, 0.5), "p95_ms": percentil(ms, 0.95), "max_ms": round(max(ms), 2) if ms else None,
                  "error": error}
        if i % 25 == 0:
            log(f"  rutas: {i}/{len(rutas)}")
    return out


def correr_selftest(post, get_json, get_text, scope: str, timeout_s: float = 900, log=print) -> dict:
    r = post("/api/diagnostics/selftest", {"passes": 1, "scope": scope})
    if r is None:
        return {"estado": "no se pudo lanzar"}
    t0 = time.monotonic()
    v: dict = {}
    while time.monotonic() - t0 < timeout_s:
        v = get_json("/api/diagnostics/selftest") or {}
        if v.get("status") not in ("running", "starting", "queued", None):
            break
        time.sleep(1.0)
    else:
        return {"estado": f"sin terminar en {timeout_s:.0f} s", "vista": {k: v.get(k) for k in ("status", "progress")}}
    md = get_text("/api/diagnostics/selftest/report") or ""
    js = get_json("/api/diagnostics/selftest/report?fmt=json") or {}
    return {"estado": v.get("status"), "segundos": round(time.monotonic() - t0, 1), "md": md, "json": js,
            "resumen": {k: x for k, x in v.items() if isinstance(x, (int, float, str)) or (k == "counts" and isinstance(x, dict))}}


def _cliente_en_proceso(datos: Path):
    os.environ["ANDROMEDA_DATA_DIR"] = str(datos / "data")
    os.environ.setdefault("ANDROMEDA_WORKSPACE", str(datos / "ws"))
    os.environ.setdefault("ANDROMEDA_SECRETS_BACKEND", "file")
    os.environ.setdefault("ANDROMEDA_SESSION_TOKEN", "diag-" + secrets.token_hex(8))
    # «testserver»: la Prueba solo usa el transporte en proceso (ASGI) con ese host; se permite SOLO en este proceso temporal
    os.environ["ANDROMEDA_ALLOWED_HOSTS"] = ",".join(x for x in (os.environ.get("ANDROMEDA_ALLOWED_HOSTS", ""), "testserver") if x)
    (datos / "data").mkdir(parents=True, exist_ok=True)
    (datos / "ws").mkdir(parents=True, exist_ok=True)
    from fastapi.testclient import TestClient
    t0 = time.perf_counter()
    from app import create_app
    app = create_app()
    t_import = time.perf_counter() - t0
    kw = {"client": ("127.0.0.1", 50000)} if "client" in inspect.signature(TestClient.__init__).parameters else {}   # «solo esta máquina»
    c = TestClient(app, base_url="http://testserver", **kw, headers={"X-Andromeda-Token": os.environ["ANDROMEDA_SESSION_TOKEN"]})   # Host permitido
    t1 = time.perf_counter()
    c.__enter__()                                     # lifespan (arranque de la app)
    return app, c, {"import_y_create_app_s": round(t_import, 3), "lifespan_s": round(time.perf_counter() - t1, 3)}


def _rss_mb() -> float | None:
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / 2**20, 1)
    except Exception:                                 # noqa: BLE001
        return None


def diagnosticar(*, url: str | None = None, token: str | None = None, reps: int = 5, selftest: str = "rapida", arranque: bool = True,
                 powermetrics: str = "no", log=print, cliente=None) -> dict:
    """`cliente`: (app, TestClient, tiempos) ya creado (pruebas). Devuelve el informe como dict."""
    sondas = Sondas()
    inf: dict = {"version": 1, "fecha": time.strftime("%Y-%m-%dT%H:%M:%S"), "modo": "en_marcha" if url else "en_proceso", "equipo": sondas.equipo()}
    mon = Monitor(1.0, sondas=sondas, powermetrics=powermetrics).iniciar()
    t_ini = mon.ahora()
    qa = None
    try:
        qa = _qa08()
    except Exception as exc:                          # noqa: BLE001
        inf["qa08_error"] = f"{type(exc).__name__}: {exc}"
    if arranque and qa is not None:
        log("· arranque real del backend (uvicorn, carpeta temporal, Ollama falso) …")
        t = mon.ahora()
        try:
            inf["arranque"] = qa.medir_una(n_rutas=5, reposo_s=2.0, n_ttft=3)
        except Exception as exc:                      # noqa: BLE001
            inf["arranque"] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        inf["arranque"]["recursos"] = mon.resumen(t, mon.ahora())
    if qa is not None:
        try:
            inf["bundle"] = qa.medir_bundle() if qa.DIST.exists() else {"nota": "frontend/dist no existe (haz `npm run build` para medirlo)"}
        except Exception as exc:                      # noqa: BLE001
            inf["bundle"] = {"error": f"{type(exc).__name__}"}
    tmp = None
    if url:
        import httpx
        hd = {"X-Andromeda-Token": token or os.environ.get("ANDROMEDA_SESSION_TOKEN", "")}
        c = httpx.Client(base_url=url.rstrip("/"), headers=hd, timeout=20, trust_env=False)

        def get(r):
            x = c.get(r)
            return x.status_code, len(x.content)
        openapi = c.get("/openapi.json").json()
        post = lambda p, b: c.post(p, json=b)                                         # noqa: E731
        get_json = lambda p: (lambda x: x.json() if x.status_code == 200 else None)(c.get(p))   # noqa: E731
        get_text = lambda p: (lambda x: x.text if x.status_code == 200 else None)(c.get(p))     # noqa: E731
        try:
            d = c.get("/api/diagnostics").json()
            inf["proceso_app"] = d.get("recursos") or d.get("proceso") or {k: v for k, v in d.items() if "rss" in k or "cpu" in k}
        except Exception:                             # noqa: BLE001
            inf["proceso_app"] = {"nota": "no disponible"}
    else:
        rss0 = _rss_mb()
        if cliente is None:
            tmp = tempfile.TemporaryDirectory(prefix="andromeda-diag-", ignore_cleanup_errors=True)   # hilos de la app pueden seguir escribiendo
            cliente = _cliente_en_proceso(Path(tmp.name))
        app, c, tiempos = cliente
        inf["arranque_en_proceso"] = {**tiempos, "rss_antes_mb": rss0, "rss_despues_mb": _rss_mb()}

        def get(r):
            x = c.get(r)
            return x.status_code, len(x.content)
        openapi = app.openapi()
        post = lambda p, b: c.post(p, json=b)                                         # noqa: E731
        get_json = lambda p: (lambda x: x.json() if x.status_code == 200 else None)(c.get(p))   # noqa: E731
        get_text = lambda p: (lambda x: x.text if x.status_code == 200 else None)(c.get(p))     # noqa: E731
    rutas = rutas_seguras(openapi)
    log(f"· latencia de {len(rutas)} rutas GET seguras × {reps} …")
    t = mon.ahora()
    inf["rutas"] = medir_rutas(get, rutas, reps, log=log)
    inf["rutas_recursos"] = mon.resumen(t, mon.ahora())
    if not url:
        inf["arranque_en_proceso"]["rss_tras_rutas_mb"] = _rss_mb()
    if selftest != "no":
        log(f"· Prueba (selftest {selftest}) …")
        t = mon.ahora()
        try:
            inf["selftest"] = correr_selftest(post, get_json, get_text, selftest, log=log)
        except Exception as exc:                      # noqa: BLE001
            inf["selftest"] = {"estado": f"error: {type(exc).__name__}: {str(exc)[:160]}"}
        inf["selftest"]["recursos"] = mon.resumen(t, mon.ahora())
    inf["recursos_total"] = mon.resumen(t_ini, mon.ahora())
    mon.parar()
    inf["fuentes"] = mon.info()
    if tmp is not None:
        try:
            c.__exit__(None, None, None)
        except Exception:                             # noqa: BLE001
            pass
        tmp.cleanup()
    inf["resumen"] = resumen(inf)
    return inf


def resumen(inf: dict) -> dict:
    rs = inf.get("rutas") or {}
    p95 = [v["p95_ms"] for v in rs.values() if v.get("p95_ms") is not None]
    lentas = sorted(((r, v["p95_ms"]) for r, v in rs.items() if v.get("p95_ms") is not None), key=lambda x: -x[1])[:10]
    return {"rutas": len(rs), "rutas_2xx": sum(1 for v in rs.values() if (v.get("http") or 0) // 100 == 2),
            "rutas_4xx": {r: v["http"] for r, v in rs.items() if 400 <= (v.get("http") or 0) < 500},
            "rutas_5xx": [r for r, v in rs.items() if (v.get("http") or 0) >= 500 and v.get("http") != 503],
            "rutas_503": [r for r, v in rs.items() if v.get("http") == 503],      # servicio degradado (p. ej. sin Ollama): aviso, no fallo
            "rutas_error": [r for r, v in rs.items() if v.get("error")],
            "p95_mediana_ms": round(statistics.median(p95), 2) if p95 else None, "lentas": lentas,
            "selftest": (inf.get("selftest") or {}).get("estado")}


def a_markdown(inf: dict) -> str:
    e, r = inf["equipo"], inf["resumen"]
    L = [f"# Diagnóstico de la app · {inf['fecha']} · modo {inf['modo']}", "",
         f"- Equipo: {e.get('chip') or '—'} · {e.get('so')} {e.get('version_so')} ({e.get('arquitectura')}) · RAM {e.get('ram_gb')} GB · Python {e.get('python')}", ""]
    a = inf.get("arranque") or {}
    if a:
        L += ["## Arranque y reposo (servidor real, carpeta temporal; qa08)", ""]
        if a.get("error"):
            L.append(f"- ERROR: {a['error']}")
        else:
            L += [f"- Arranque hasta /api/health: **{a.get('arranque_ms')} ms** · reposo: RSS {a.get('reposo_mem_mb')} MB, CPU {a.get('reposo_cpu_pct')} %",
                  f"- TTFT con Ollama falso: p50 {(a.get('ttft_ms') or {}).get('p50')} ms · p95 {(a.get('ttft_ms') or {}).get('p95')} ms"]
    ap = inf.get("arranque_en_proceso")
    if ap:
        L += [f"- En proceso: import+create_app {ap.get('import_y_create_app_s')} s · lifespan {ap.get('lifespan_s')} s · RSS {ap.get('rss_antes_mb')} → "
              f"{ap.get('rss_despues_mb')} → {ap.get('rss_tras_rutas_mb')} MB (antes / tras arrancar / tras el barrido)"]
    if inf.get("proceso_app"):
        L.append(f"- Proceso de la app en marcha: {json.dumps(inf['proceso_app'], ensure_ascii=False)[:300]}")
    b = inf.get("bundle") or {}
    L += ["", "## Bundle del frontend", "", "- " + (", ".join(f"{k}: {v}" for k, v in b.items()) or "—")]
    L += ["", f"## Rutas GET seguras ({r['rutas']}; 2xx {r['rutas_2xx']}; mediana de p95 {r['p95_mediana_ms']} ms)", "",
          "| ruta | HTTP | p50 ms | p95 ms | máx ms | bytes | error |", "|---|---|---|---|---|---|---|"]
    for ruta, v in sorted((inf.get("rutas") or {}).items(), key=lambda kv: -(kv[1].get("p95_ms") or 0)):
        L.append(f"| {ruta} | {v.get('http')} | {v.get('p50_ms')} | {v.get('p95_ms')} | {v.get('max_ms')} | {v.get('bytes')} | {v.get('error') or ''} |")
    if r["rutas_503"]:
        L += ["", "**Rutas 503 (degradado, p. ej. sin Ollama):** " + ", ".join(r["rutas_503"])]
    if r["rutas_4xx"]:
        L += ["", "**Rutas con 4xx** (403 = token/host; 404/405/422 = necesita datos o no aplica): " + ", ".join(f"{k} ({v})" for k, v in r["rutas_4xx"].items())]
    if r["rutas_5xx"] or r["rutas_error"]:
        L += ["", "**Rutas con 5xx o error:** " + ", ".join(r["rutas_5xx"] + r["rutas_error"])]
    st = inf.get("selftest")
    if st:
        L += ["", "## Prueba (selftest)", "", f"- Estado: {st.get('estado')} · {st.get('segundos')} s · resumen: {json.dumps(st.get('resumen') or {}, ensure_ascii=False)[:300]}",
              "- Informe completo en el fichero `-selftest.md` junto a este."]
    L += ["", "## Recursos del equipo durante el diagnóstico", ""]
    rt = inf.get("recursos_total") or {}
    L += [f"- CPU media/pico {rt.get('cpu_total_media_pct')}/{rt.get('cpu_total_pico_pct')} % · RAM pico {rt.get('ram_pico_mb')} MB · "
          f"RSS andromeda pico {rt.get('rss_andromeda_pico_mb')} MB · GPU media {rt.get('gpu_uso_media_pct')} % ({rt.get('gpu_fuente')})",
          f"- Energía {rt.get('energia_j')} J · potencia media {rt.get('potencia_media_w')} W ({rt.get('energia_fuente')}) · térmico {rt.get('termico_peor')}"]
    return "\n".join(L) + "\n"


def guardar(inf: dict, salida: Path) -> list[Path]:
    salida.mkdir(parents=True, exist_ok=True)
    base = salida / f"diagnostico-{time.strftime('%Y%m%d-%H%M%S')}"
    st = inf.get("selftest") or {}
    rutas = []
    if st.get("md") or st.get("json"):
        p1, p2 = base.with_name(base.name + "-selftest.md"), base.with_name(base.name + "-selftest.json")
        p1.write_text(st.pop("md", "") or "", encoding="utf-8")
        p2.write_text(json.dumps(st.pop("json", {}) or {}, ensure_ascii=False, indent=1), encoding="utf-8")
        rutas += [p1, p2]
    md, js = base.with_suffix(".md"), base.with_suffix(".json")
    js.write_text(json.dumps(inf, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    md.write_text(a_markdown(inf), encoding="utf-8")
    return [md, js, *rutas]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Diagnóstico global de la app (rutas, arranque, memoria, bundle, selftest, recursos)")
    ap.add_argument("--url", default="", help="mide la app EN MARCHA en esta URL (p. ej. http://127.0.0.1:8000)")
    ap.add_argument("--token", default="", help="token de sesión de la app en marcha (o ANDROMEDA_SESSION_TOKEN)")
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--selftest", default="rapida", choices=("rapida", "completa", "no"))
    ap.add_argument("--sin-arranque", action="store_true", help="no lanza el backend real para medir el arranque (qa08)")
    ap.add_argument("--powermetrics", default="no", choices=("auto", "no"))
    ap.add_argument("--salida", default=str(LOGS))
    a = ap.parse_args(argv)
    inf = diagnosticar(url=a.url or None, token=a.token or None, reps=a.reps, selftest=a.selftest, arranque=not a.sin_arranque,
                       powermetrics=a.powermetrics)
    rutas = guardar(inf, Path(a.salida))
    r = inf["resumen"]
    print(f"Rutas: {r['rutas']} (2xx {r['rutas_2xx']}, 4xx {len(r['rutas_4xx'])}, 5xx {len(r['rutas_5xx'])}, error {len(r['rutas_error'])}) · selftest: {r['selftest']}")
    print("Ficheros:\n  " + "\n  ".join(str(p) for p in rutas))
    return 1 if r["rutas_5xx"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
