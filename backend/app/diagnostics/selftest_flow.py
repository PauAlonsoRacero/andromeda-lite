"""selftest_flow.py — chat extremo a extremo, niveles de potencia, agente, consola y el orquestador de la Prueba."""
from __future__ import annotations

import asyncio
import time

import httpx

from app.observability import diagnostics as diag
from app.diagnostics import selftest as core
from app.diagnostics.selftest import FAIL, OK, TAG, WARN, Cancelled, Run, Skip
from app.diagnostics.selftest_scenarios import _skip, embeddings, memoria, modelos, servicios
from app.diagnostics.selftest_escala import escala
from app.diagnostics.selftest_interfaz import interfaz
from app.diagnostics.selftest_memoria import memoria_unificada
from app.diagnostics.selftest_seguridad import seguridad
from app.diagnostics import selftest_coverage as cov
from app.diagnostics import selftest_features as feat
from app.diagnostics import selftest_v10 as feat10
from app.diagnostics.selftest_steps import _DIAS, Ctx, barrido, idioma, sistema

CHAT = [
    ("OK literal", "Responde solo con la palabra OK.", lambda t: "ok" in t.lower(), False),
    ("Aritmética", "¿Cuánto es 17 por 23? Responde solo con el número.", lambda t: "391" in t, False),
    ("Script PHP", "Crea un script en PHP que imprima hola mundo.", lambda t: "<?php" in t.lower() or "echo" in t.lower(), False),
    ("Fecha de hoy", "¿Qué día de la semana es hoy?", lambda t: _DIAS[time.localtime().tm_wday] in t.lower(), False),
    ("Idioma español", "Explícame brevemente qué es Docker.", lambda t: idioma(t) == "es", False),
]


async def chat(x: Ctx) -> None:
    run = x.run
    if not x.ollama_ok or not x.llms:
        await run.step("Chat", "Sin LLM", lambda: _skip("Ollama apagado o sin modelos"))
        return
    casos = CHAT if run.scope == "completa" else CHAT[:3]
    run.total_est += len(casos) + (1 if run.scope == "completa" else 0)
    for nombre, prompt, check, _ in casos:
        async def f(prompt=prompt, check=check):
            r = await x.chat(prompt)
            if r["error"]:
                raise RuntimeError(r["error"])
            st, notas = OK, []
            if not r["text"].strip():
                st, notas = FAIL, ["respuesta vacía"]
            elif not check(r["text"]):
                st, notas = WARN, ["el contenido no es el esperado"]
            if r["ttft_ms"] and r["ttft_ms"] > 15000:
                st = WARN if st == OK else st
                notas.append(f"primer token tras {r['ttft_ms']} ms")
            meta = r["meta"] or {}
            return {"status": st, "ttft_ms": r["ttft_ms"], "total_ms": r["total_ms"], "trozos": r["chunks"], "caracteres": len(r["text"]),
                    "modelos": r["models"], "estrategia": meta.get("strategy"), "tokens_meta": {k: meta[k] for k in meta if "token" in k.lower()},
                    "respuesta": r["text"][:500], "detail": f"1.er token {r['ttft_ms']} ms, total {r['total_ms']} ms, {len(r['text'])} car." + (" · " + ", ".join(notas) if notas else "")}
        await run.step("Chat", nombre, f, timeout=420)

    if run.scope == "completa":
        async def web():
            if not x.search_ok:
                raise Skip("la búsqueda web no devolvió resultados antes")
            r = await x.chat("Busca en internet el precio de un Audi TT MK3 de segunda mano y dame un enlace.", web_search=True, incognito=False)
            hay_url = "http" in r["text"]
            return {"status": OK if r["text"].strip() and hay_url else WARN, "ttft_ms": r["ttft_ms"], "total_ms": r["total_ms"], "respuesta": r["text"][:500],
                    "detail": f"total {r['total_ms']} ms · {'con enlace' if hay_url else 'SIN enlace en la respuesta'}"}
        await run.step("Chat", "Con búsqueda web", web, timeout=600)


async def niveles(x: Ctx) -> None:
    run = x.run

    async def api():
        r = await x.c.get("/api/models/levels/generalist")
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        d = r.json()
        prev = d.get("forced_level")
        p = await x.c.put("/api/models/levels/generalist/force", json={"level": "low"})
        g = (await x.c.get("/api/models/levels/generalist")).json().get("forced_level")
        await x.c.put("/api/models/levels/generalist/force", json={"level": prev})
        ok = p.status_code == 200 and g == "low"
        lv = {k: {"modelo": v.get("model_name"), "instalado": v.get("installed"), "disponible": v.get("available")} for k, v in (d.get("levels") or {}).items()}
        return {"status": OK if ok else FAIL, "niveles": lv, "activo": d.get("active_model"), "detail": f"fijar/restaurar nivel {'OK' if ok else 'FALLA'}; " +
                ", ".join(f"{k}={v['modelo']}{'' if v['instalado'] else ' (sin descargar)'}" for k, v in lv.items())}
    row = await run.step("Potencia", "API de niveles (fijar y restaurar)", api, timeout=30)
    if run.scope != "completa" or not row or row["status"] == FAIL:
        return
    for lvl, v in (row["metrics"].get("niveles") or {}).items():
        if not v.get("instalado") or not v.get("disponible"):
            continue
        run.total_est += 1

        async def f(lvl=lvl, v=v):
            r = await x.chat("Responde solo con la palabra OK.", specialist_levels={"generalist": lvl})
            if r["error"]:
                raise RuntimeError(r["error"])
            usado = ",".join(r["models"]) or "?"
            st = OK if r["text"].strip() else FAIL
            if st == OK and not r["models"]:
                st = FAIL                                  # el evento final trae `model_used`: sin él no se puede verificar el nivel
            if st == OK and r["models"] and v["modelo"] and not any(m.split(":")[0] == v["modelo"].split(":")[0] for m in r["models"]):
                st = WARN
            return {"status": st, "nivel": lvl, "esperado": v["modelo"], "usado": usado, "ttft_ms": r["ttft_ms"], "total_ms": r["total_ms"],
                    "detail": f"nivel {lvl}: esperaba {v['modelo']}, respondió {usado}, {r['total_ms']} ms" + ("" if st == OK else (" — NO coincide" if r["models"] else " — el chat no informó del modelo usado (model_used): nivel sin verificar"))}
        await run.step("Potencia", f"Nivel {lvl} de extremo a extremo", f, timeout=600)


async def agente(x: Ctx) -> None:
    run = x.run
    if run.scope != "completa":
        return
    if not x.ollama_ok or not x.llms:
        return
    run.total_est += 1
    modelo = x.active or x.llms[0]["name"]

    async def f():
        ruta = f"{TAG}/hola.txt"
        r = await x.c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": f"Crea el archivo {ruta} con el texto: hola desde la prueba"}],
                                                      "model": modelo, "mode": "act"})
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
        jid = r.json().get("job_id") or r.json().get("id")
        t0, estado, ev = time.time(), "running", []
        while time.time() - t0 < 300:
            p = (await x.c.get(f"/api/agent/jobs/{jid}")).json()
            estado, ev = p.get("status"), p.get("events") or []
            if estado not in ("running", "waiting_approval"):
                break
            if estado == "waiting_approval":
                await x.c.post(f"/api/agent/jobs/{jid}/cancel")
                break
            await asyncio.sleep(1.0)
        existe = ruta.split("/")[-1] in (await x.c.get("/api/files/read", params={"path": ruta})).text
        tipos: dict = {}
        for e in ev:
            tipos[e.get("type")] = tipos.get(e.get("type"), 0) + 1
        await x.c.post("/api/files/delete", json={"path": TAG, "permanent": True, "confirm": True})
        ok = estado in ("done", "completed", "finished") and existe
        return {"status": OK if ok else WARN, "estado": estado, "eventos": tipos, "archivo_creado": existe, "modelo": modelo,
                "detail": f"estado {estado}; archivo {'creado' if existe else 'NO creado'}; eventos {sum(tipos.values())}"}
    await run.step("Agente", "Crear un archivo con herramientas", f, timeout=330)


async def consola(x: Ctx) -> None:
    async def f():
        diag.log("prueba", f"{TAG} latido", level="info")
        ev = [e for e in diag.get_events() if TAG in str(e.get("event", ""))]
        s = diag.stats()
        return {"status": OK if ev else FAIL, "eventos_en_memoria": s.get("count") or s.get("total") or s.get("events"), "archivo": s.get("file"),
                "detail": f"la consola {'registra' if ev else 'NO registra'} eventos; {s.get('count') or s.get('events') or '?'} en memoria"}
    await x.run.step("Consola", "Registro de diagnóstico", f, timeout=15)


_ACTIVE: Run | None = None


def current() -> Run | None:
    return _ACTIVE


async def main(run: Run) -> None:
    from app.diagnostics import selftest_report as rep
    app = run.app
    base = app.state.settings.ollama_base_url
    run.sampler = core.Sampler(base)
    run.status = "running"
    try:
        run.env = core.environment(app)
        run.diag_since = (diag.get_events()[-1]["seq"] if diag.get_events() else 0)
        run.sampler.start()
        headers = {"X-Andromeda-Internal": getattr(app.state, "internal_token", ""), **run.fwd_headers}
        # Producción: bucle local real (Host 127.0.0.1:puerto, que la app permite). Tests: llamada directa a la app.
        host = run.base_url.split("//", 1)[-1].split("/", 1)[0].split(":")[0]
        transport = httpx.ASGITransport(app=app) if host == "testserver" else None
        run.rec = cov.Recorder(app)
        async with httpx.AsyncClient(transport=transport, base_url=run.base_url.rstrip("/"), headers=headers, timeout=httpx.Timeout(None, connect=10.0), trust_env=False,
                                     event_hooks=run.rec.hooks()) as c:
            x = Ctx(run, c, base)
            for p in range(1, run.passes + 1):
                run.passno = p
                run.total_est += 8
                await sistema(x)
                await barrido(x)
                await cov.get_parametrizado(x)
                await cov.robustez(x)
                await feat.todo(x)
                await feat10.todo(x)            # QA-03: importador, uistate, copias, plugins/KV/CLI, trazas
                await modelos(x)
                await memoria_unificada(x)
                await seguridad(x)
                await escala(x)
                await interfaz(x)
                await embeddings(x)
                await memoria(x)
                await servicios(x)
                await chat(x)
                await niveles(x)
                await agente(x)
                await consola(x)
        run.status = "done"
    except (Cancelled, asyncio.CancelledError):
        run.status = "cancelled"
    except Exception as e:                                         # noqa: BLE001
        run.status, run.error = "error", f"{type(e).__name__}: {e}"
        core.logger.exception("la prueba falló")
    finally:
        run.current = ""
        try:
            await run.sampler.stop()
            from app.providers import single_model as sm
            if getattr(sm, "get_active", None) and sm.get_active():
                await sm.ensure(base, sm.get_active(), force=True)    # deja cargado el modelo de la sesión, no el último de la prueba
        except Exception:                                             # noqa: BLE001
            pass
        run.finished = time.time()
        try:
            run.report_paths = rep.save(run)
        except Exception as e:                                        # noqa: BLE001
            core.logger.exception("no se pudo guardar el informe")
            run.error = (run.error or "") + f" informe: {type(e).__name__}: {e}"
        finally:
            run.closed = True


def start(app, passes: int = 2, scope: str = "completa", base_url: str = "http://testserver", fwd_headers: dict | None = None) -> Run:
    global _ACTIVE
    if _ACTIVE and _ACTIVE.status in ("starting", "running"):
        raise RuntimeError("ya hay una prueba en marcha")
    run = Run(app, max(1, min(int(passes), 2)), scope if scope in ("rapida", "completa") else "completa")
    run.base_url, run.fwd_headers = base_url, dict(fwd_headers or {})
    _ACTIVE = run
    run.task = asyncio.create_task(main(run))
    return run
