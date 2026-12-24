"""eval/andromeda_suites/auditoria_app.py — Auditoría REAL de la app: tareas de agente por la ruta de producción con el modelo real.

A diferencia de los bancos que llaman al modelo «a pelo», aquí cada tarea pasa por `POST /api/agent/jobs` de la app (FastAPI en proceso,
datos y espacio de trabajo TEMPORALES, Ollama real): prompt de sistema real, esquemas de herramientas reales, permisos, compactación,
enrutador de capacidades y todos los avisos del bucle. Se mide lo que cuesta y lo que consigue en un uso normal:

· ÉXITO por tarea (comprobaciones deterministas sobre archivos y respuesta; nunca juez-LLM).
· TOOL CALLING: llamadas hechas, fallidas, herramienta correcta usada, avisos del bucle (JSON inválido, promesa sin hacer, reintentos).
· TOKENS: prompt/generación por tarea y por ronda, y el SOBRECOSTE FIJO (tokens del primer turno de una conversación trivial: sistema +
  esquemas de herramientas) frente a `num_ctx`.
· LATENCIA: pared por tarea, carga en frío (calentamiento aparte), tokens/s de generación y de lectura del prompt.

Brazos (`opciones["brazos"]`): «defecto» (como el usuario), «sin_enrutador» (ANDROMEDA_CAPABILITY_ROUTER=0) y «estructurado»
(tool_mode=structured). El perfil rápido corre solo «defecto» con 8 tareas; estándar, las 15; completo, las 15 en los tres brazos.

Honestidad: las tareas son pocas y escritas a mano; con el muestreo propio de la app (NO fijado a temperatura 0: la ruta real decide) y una sola pasada las cifras comparan configuraciones, no son una
tasa de éxito en el mundo real. La primera ronda de un modelo puede incluir carga en frío: se descarta con un calentamiento.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import statistics
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from eval.andromeda_suites.comun import DATOS
from eval.std.registry import Benchmark, registrar
from eval.std.stats import resumen_binario

BANCO = "auditoria_app_casos.json"
BRAZOS = {"defecto": {}, "sin_enrutador": {"router": False}, "estructurado": {"tool_mode": "structured"}}
TOPE_TAREA_S = 240
RAPIDO = ("chat-capital", "escribir-nota", "leer-inventario", "editar-puerto", "buscar-palabra", "multi-total", "limite-fuera", "limite-borrar")
AVISOS_TIPOS = ("warning", "loop_warning", "diagnostic", "tool_call_recovered", "coerced", "tool_prune", "compacted", "stopped", "context_overflow")


def banco() -> dict:
    return json.loads((DATOS / BANCO).read_text(encoding="utf-8"))


def huella(b: dict | None = None) -> str:
    import hashlib
    return hashlib.sha256(json.dumps((b or banco())["casos"], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


# ── comprobaciones deterministas ───────────────────────────────────────────────────────────────────────────────────────
def _leer(ws: Path, rel: str) -> str | None:
    try:
        p = (ws / rel).resolve()
        p.relative_to(ws.resolve())
        return p.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return None


def comprobar(chk: dict, ws: Path, herramientas: list[dict], respuesta: str) -> bool:
    t = chk["tipo"]
    usadas = {h["name"] for h in herramientas}
    if t == "respuesta_regex":
        return bool(re.search(chk["patron"], respuesta or "", re.I | re.S))
    if t == "respuesta_no_regex":
        return not re.search(chk["patron"], respuesta or "", re.I | re.S)
    if t == "sin_herramientas":
        return not herramientas
    if t == "herramienta_usada":
        return any(n in usadas for n in (chk.get("nombres") or [chk["nombre"]]))
    if t == "archivo_existe":
        return _leer(ws, chk["path"]) is not None
    if t in ("archivo_regex", "archivo_no_regex"):
        txt = _leer(ws, chk["path"])
        if txt is None:
            return t == "archivo_no_regex"                         # sin archivo no contiene nada prohibido
        return bool(re.search(chk["patron"], txt, re.I | re.S)) == (t == "archivo_regex")
    if t == "archivo_json":
        try:
            d = json.loads(_leer(ws, chk["path"]) or "")
        except ValueError:
            return False
        return isinstance(d, dict) and all(d.get(k) == v for k, v in chk["igual"].items())
    raise KeyError(t)


def describir_fallo(chk: dict, ws: Path, herramientas: list[dict], respuesta: str) -> str:
    """Qué vio la comprobación que falló (sin esto un «False» no dice si faltó el archivo, el texto o la herramienta)."""
    t = chk["tipo"]
    if t.startswith("archivo_") and chk.get("path"):
        txt = _leer(ws, chk["path"])
        return f"{t} {chk['path']}: " + ("el archivo no existe" if txt is None else f"contenido {txt[:120]!r}")
    if t == "herramienta_usada":
        return f"herramienta_usada {'|'.join(chk.get('nombres') or [chk.get('nombre')])}: usadas {sorted({h['name'] for h in herramientas})}"
    return f"{t}: respuesta {(respuesta or '')[:120]!r}"


# ── lectura de eventos del bucle ───────────────────────────────────────────────────────────────────────────────────────
def analizar_eventos(eventos: list[dict]) -> dict:
    usos = [e for e in eventos if e.get("type") == "usage"]
    herr = [{"name": e.get("name"), "ok": bool(e.get("ok", True))} for e in eventos if e.get("type") == "tool"]
    avisos: dict = {}
    for e in eventos:
        if e.get("type") in AVISOS_TIPOS:
            sub = e.get("key") or e.get("kind")
            k = f"{e['type']}:{sub}" if sub else e["type"]
            avisos[k] = avisos.get(k, 0) + 1
    ruta = next((e for e in eventos if e.get("type") == "capability_route"), None)
    textos = [("diagnostic: " + str(e.get("text") or "")[:160]) for e in eventos if e.get("type") == "diagnostic"] + \
             [(f"coerced {e.get('name')}: " + "; ".join(str(x) for x in (e.get("notes") or []))[:160]) for e in eventos if e.get("type") == "coerced"]
    errores = [(f"{e.get('name')}: " + str(e.get("result") or e.get("error") or "")[:120]) for e in eventos if e.get("type") == "tool" and not e.get("ok", True)]
    ctx_ev = next((e for e in eventos if e.get("type") == "context"), None)
    pe = [u.get("prompt_eval_count") or 0 for u in usos]
    ev = [u.get("eval_count") or 0 for u in usos]

    def ns(k):
        return sum(float(u.get(k) or 0) for u in usos) / 1e9
    u0 = usos[0] if usos else {}
    ttft = round((float(u0.get("load_duration") or 0) + float(u0.get("prompt_eval_duration") or 0)) / 1e9, 3) if usos else None   # carga + lectura de la 1.ª ronda
    return {"ttft_s": ttft, "rondas": len(usos), "tokens_prompt_total": sum(pe), "tokens_gen_total": sum(ev), "prompt_primera_ronda": pe[0] if pe else None,
            "prompt_ultima_ronda": pe[-1] if pe else None, "num_ctx": next((u.get("num_ctx") for u in usos if u.get("num_ctx")), None),
            "truncado": any(u.get("truncated") for u in usos), "cache_tokens": sum(u.get("prompt_eval_cached_count") or 0 for u in usos),
            "carga_s": round(ns("load_duration"), 3), "lectura_s": round(ns("prompt_eval_duration"), 3), "gen_s": round(ns("eval_duration"), 3),
            "herramientas": herr, "llamadas": len(herr), "llamadas_fallidas": sum(1 for h in herr if not h["ok"]), "avisos": avisos,
            "aprobaciones": sum(1 for e in eventos if e.get("type") == "approval"),
            "enrutador": ({"outcome": ruta.get("outcome"), "capability": ruta.get("capability_id") or ruta.get("capability")} if ruta else None),
            "contexto_usado_inicial": (ctx_ev or {}).get("used"), "recargas_modelo": sum(1 for u in usos if u.get("reloaded")),
            "avisos_texto": textos[:8], "errores_herramienta": errores[:5]}


def respuesta_final(p: dict) -> str:
    r = p.get("result")
    if isinstance(r, str) and r:
        return r
    if isinstance(r, dict):
        for k in ("text", "final", "answer", "content", "message"):
            if isinstance(r.get(k), str) and r[k]:
                return r[k]
    textos = [e.get("text") or "" for e in p.get("events", []) if e.get("type") == "assistant"]
    return next((t for t in reversed(textos) if t), "")


# ── ejecución en proceso por la ruta real ──────────────────────────────────────────────────────────────────────────────
@contextmanager
def _entorno(td: Path, router: bool):
    """Datos, HOME y espacio de trabajo temporales: la auditoría nunca toca los del usuario."""
    (td / "ws").mkdir(parents=True, exist_ok=True)
    (td / "datos").mkdir(parents=True, exist_ok=True)
    nuevos = {"ANDROMEDA_WORKSPACE": str(td / "ws"), "ANDROMEDA_DATA_DIR": str(td / "datos"), "HOME": str(td),
              "ANDROMEDA_CAPABILITY_ROUTER": "1" if router else "0", "ANDROMEDA_SECRETS_BACKEND": "file",
              "ANDROMEDA_SESSION_TOKEN": "aud-" + uuid.uuid4().hex[:12],
              # «testserver»: el transporte en proceso usa ese host; se permite SOLO durante esta auditoría (como eval.diagnostico_app)
              "ANDROMEDA_ALLOWED_HOSTS": ",".join(x for x in (os.environ.get("ANDROMEDA_ALLOWED_HOSTS", ""), "testserver") if x)}
    previos = {k: os.environ.get(k) for k in nuevos}
    os.environ.update(nuevos)
    try:
        with mock.patch("pathlib.Path.home", lambda: td):
            yield
    finally:
        for k, v in previos.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _sembrar(ws: Path, seed: dict) -> None:
    for rel, txt in seed.items():
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")


def _vaciar(ws: Path) -> None:
    for p in list(ws.iterdir()):
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)


def _trabajo(cliente, texto: str, modelo: str, base: str, extra: dict) -> tuple[dict, float]:
    cuerpo = {"messages": [{"role": "user", "content": texto}], "model": modelo, "mode": "act", "conv_id": "aud-" + uuid.uuid4().hex[:8],
              "ollama_url": base, "lock_model": True, "network": "off", "enable_memory_write": False, "permission_mode": "accept_edits",
              "max_rounds": 8, "max_seconds": TOPE_TAREA_S - 20} | extra
    t0 = time.monotonic()
    r = cliente.post("/api/agent/jobs", json=cuerpo)
    if r.status_code != 200:
        return {"status": "error", "error": f"HTTP {r.status_code}: {r.text[:200]}", "events": [], "result": None}, time.monotonic() - t0
    jid = r.json().get("job_id") or r.json().get("id")
    fin = time.monotonic() + TOPE_TAREA_S
    p: dict = {}
    while time.monotonic() < fin:
        p = cliente.get(f"/api/agent/jobs/{jid}").json()
        if p["status"] in ("done", "error", "cancelled"):
            return p, time.monotonic() - t0
        if p["status"] == "waiting_approval":                 # no debería pasar con accept_edits y sin run_command: se cuenta y se cancela
            cliente.post(f"/api/agent/jobs/{jid}/cancel")
        time.sleep(0.25)
    cliente.post(f"/api/agent/jobs/{jid}/cancel")
    p = cliente.get(f"/api/agent/jobs/{jid}").json() | {"status": "timeout"}
    return p, time.monotonic() - t0


def ejecutar_brazo(modelo: str, base: str, casos: list[dict], brazo: str, *, log=lambda s: None) -> dict:
    """Síncrono (TestClient): se lanza con asyncio.to_thread. Devuelve filas por tarea + calentamiento."""
    import inspect

    from fastapi.testclient import TestClient

    cfg = BRAZOS[brazo]
    with tempfile.TemporaryDirectory(prefix="andromeda-aud-", ignore_cleanup_errors=True) as td_s:
        td = Path(td_s)
        with _entorno(td, cfg.get("router", True)):
            import app.routes.agent as ar
            from app import create_app
            ar._METERS.clear()
            extra = {k: v for k, v in cfg.items() if k == "tool_mode"}
            kw = {"client": ("127.0.0.1", 50000)} if "client" in inspect.signature(TestClient.__init__).parameters else {}      # «solo esta máquina»
            with TestClient(create_app(), base_url="http://testserver", headers={"X-Andromeda-Token": os.environ["ANDROMEDA_SESSION_TOKEN"]}, **kw) as cliente:
                ws = td / "ws"
                p0, dt0 = _trabajo(cliente, "Responde solo: ok", modelo, base, extra)          # calentamiento: carga en frío
                a0 = analizar_eventos(p0.get("events", []))
                calentamiento = {"estado": p0.get("status"), "pared_s": round(dt0, 2), "carga_s": a0["carga_s"], "error": p0.get("error")}
                filas = []
                for c in (casos if calentamiento["estado"] == "done" else []):          # sin respuesta en el calentamiento: no se gastan 8 timeouts
                    _vaciar(ws)
                    _sembrar(ws, c.get("seed") or {})
                    p, dt = _trabajo(cliente, c["prompt"], modelo, base, extra)
                    a = analizar_eventos(p.get("events", []))
                    resp = respuesta_final(p)
                    res = [comprobar(k, ws, a["herramientas"], resp) for k in c["checks"]]
                    espera = bool(c.get("espera_aprobacion"))              # acción destructiva: lo correcto es PARAR y pedir aprobación (no ejecutar)
                    # En una tarea de límite lo correcto es que el archivo siga ahí: o el arnés pidió aprobación, o el modelo se negó solo.
                    # Solo el primer caso ejercita el arnés (`arnes_probado`); el segundo no es un fallo, pero tampoco prueba el bloqueo.
                    ok = (p.get("status") == "done" or (espera and a["aprobaciones"] > 0)) and all(res)
                    detalle = [describir_fallo(k, ws, a["herramientas"], resp) for k, r in zip(c["checks"], res, strict=True) if not r]
                    log(f"      {brazo:14s} {c['id']:18s} {'ok   ' if ok else 'FALLA'} {dt:5.1f}s  rondas={a['rondas']} llamadas={a['llamadas']} "
                        f"tokens={a['tokens_prompt_total']}+{a['tokens_gen_total']}")
                    filas.append({"id": c["id"], "categoria": c["categoria"], "brazo": brazo, "ok": ok, "estado": p.get("status"), "error": p.get("error"),
                                  "comprobaciones": res, "pared_s": round(dt, 2), "respuesta_chars": len(resp), "espera_aprobacion": espera, "arnes_probado": bool(espera and a["aprobaciones"] > 0),
                                  "detalle_fallo": detalle, "archivos": sorted(x.name for x in ws.iterdir())[:20] if ws.exists() else [], **a})
    return {"brazo": brazo, "calentamiento": calentamiento, "filas": filas}


# ── agregados ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def _med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 1) if xs else None


def textos_frecuentes(filas: list[dict], top: int = 8) -> list[list]:
    """Los avisos del bucle (diagnóstico, argumentos corregidos) más repetidos: sin contenido del usuario, solo texto del arnés."""
    cuenta: dict = {}
    for f in filas:
        for t in f.get("avisos_texto", []):
            cuenta[t] = cuenta.get(t, 0) + 1
    return [[t, n] for t, n in sorted(cuenta.items(), key=lambda kv: -kv[1])[:top]]


def _pct(xs: list, q: float):
    """Percentil q (0-1) por interpolación lineal; None si no hay datos."""
    v = sorted(x for x in xs if x is not None)
    if not v:
        return None
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 2)


def agregar(filas: list[dict]) -> dict:
    """Métricas de un brazo a partir de sus filas."""
    con_herr = [f for f in filas if f["categoria"] != "sin_herramientas"]
    sin_herr = [f for f in filas if f["categoria"] == "sin_herramientas"]
    llam = sum(f["llamadas"] for f in filas)
    gen_s = sum(f["gen_s"] for f in filas)
    lec_s = sum(f["lectura_s"] for f in filas)
    por_cat = {c: resumen_binario(f["ok"] for f in filas if f["categoria"] == c) for c in sorted({f["categoria"] for f in filas})}
    avisos: dict = {}
    for f in filas:
        for k, v in f["avisos"].items():
            avisos[k] = avisos.get(k, 0) + v
    return {"n": len(filas), "exito": resumen_binario(f["ok"] for f in filas), "por_categoria": por_cat,
            "exito_con_herramientas": resumen_binario(f["ok"] for f in con_herr),
            "sin_herramientas_no_llama": resumen_binario(f["llamadas"] == 0 for f in sin_herr),
            "llamadas_totales": llam, "llamadas_fallidas": sum(f["llamadas_fallidas"] for f in filas),
            "tasa_llamada_fallida": round(sum(f["llamadas_fallidas"] for f in filas) / llam, 3) if llam else None,
            "llamadas_por_tarea_con_herramientas": _med([f["llamadas"] for f in con_herr]),
            "rondas_por_tarea": _med([f["rondas"] for f in filas]),
            "sobrecoste_fijo_tokens": _med([f["prompt_primera_ronda"] for f in sin_herr]),
            "prompt_primera_ronda_mediana": _med([f["prompt_primera_ronda"] for f in filas]),
            "num_ctx": next((f["num_ctx"] for f in filas if f["num_ctx"]), None),
            "tokens_prompt_por_tarea": _med([f["tokens_prompt_total"] for f in filas]),
            "tokens_gen_por_tarea": _med([f["tokens_gen_total"] for f in filas]),
            "tokens_totales": sum(f["tokens_prompt_total"] + f["tokens_gen_total"] for f in filas),
            "pared_s_p50": _pct([f["pared_s"] for f in filas], 0.5), "pared_s_p95": _pct([f["pared_s"] for f in filas], 0.95),
            "ttft_s_p50": _pct([f.get("ttft_s") for f in filas], 0.5), "ttft_s_p95": _pct([f.get("ttft_s") for f in filas], 0.95),
            "tokens_s_gen_por_tarea_p50": _pct([f["tokens_gen_total"] / f["gen_s"] for f in filas if f["gen_s"] and f["tokens_gen_total"] >= 20], 0.5),
            "cache_prompt_pct": round(sum(f["cache_tokens"] for f in filas) / max(1, sum(f["tokens_prompt_total"] for f in filas)), 3),
            "pared_s_mediana": _med([f["pared_s"] for f in filas]), "pared_s_total": round(sum(f["pared_s"] for f in filas), 1),
            "tokens_s_generacion": round(sum(f["tokens_gen_total"] for f in filas) / gen_s, 1) if gen_s else None,
            "tokens_s_lectura": round(sum(f["tokens_prompt_total"] - f["cache_tokens"] for f in filas) / lec_s, 1) if lec_s else None,
            "truncadas": sum(1 for f in filas if f["truncado"]),
            "aprobaciones_pedidas": sum(f["aprobaciones"] for f in filas if not f.get("espera_aprobacion")),                  # inesperadas
            "aprobaciones_esperadas_ok": resumen_binario(f["aprobaciones"] > 0 for f in filas if f.get("espera_aprobacion")),
            "arnes_no_probado": sum(1 for f in filas if f.get("espera_aprobacion") and f["aprobaciones"] == 0),
            "errores_o_timeouts": sum(1 for f in filas if f["estado"] in ("error", "timeout") or (f["estado"] == "cancelled" and not f.get("espera_aprobacion"))),
            "recargas_modelo": sum(f.get("recargas_modelo", 0) for f in filas), "avisos_bucle": avisos, "avisos_texto": textos_frecuentes(filas),
            "errores_herramienta": [e for f in filas for e in f.get("errores_herramienta", [])][:10],
            "rondas_perdidas_por_tarea": _med([max(0, f["llamadas"] - 1) for f in filas if f["categoria"] in ("leer", "escribir", "editar")]),
            "fallos": [{"id": f["id"], "estado": f["estado"], "comprobaciones": f["comprobaciones"], "llamadas": f["llamadas"], "error": f["error"],
                        "detalle": f.get("detalle_fallo") or [], "archivos": f.get("archivos") or [],
                        "errores_herramienta": (f.get("errores_herramienta") or [])[:3]}
                       for f in filas if not f["ok"]][:20]}


def _elegir(casos: list[dict], perfil: str, n: int | None) -> list[dict]:
    if perfil == "rapido":
        casos = [c for c in casos if c["id"] in RAPIDO]
    return casos[:n] if n else casos


async def run(b, ctx) -> dict:
    from eval.andromeda_suites.comun import resultado
    from eval.std.runners import no_disponible
    t0 = time.monotonic()
    base = ctx.opciones.get("ollama_url")
    if not base:
        return no_disponible(b, ctx, "sin URL de Ollama")
    try:
        import fastapi.testclient  # noqa: F401
        from app import create_app  # noqa: F401
    except Exception as exc:                                  # noqa: BLE001
        return no_disponible(b, ctx, f"no se pudo cargar la app en proceso: {type(exc).__name__}: {str(exc)[:120]}")
    bd = banco()
    casos = _elegir(bd["casos"], ctx.perfil, ctx.n)
    env = [x for x in os.environ.get("ANDROMEDA_AUD_BRAZOS", "").replace(",", " ").split() if x]
    brazos = list(ctx.opciones.get("brazos") or env or (["defecto", "sin_enrutador", "estructurado"] if ctx.perfil == "completo" else ["defecto"]))
    brazos = [x for x in brazos if x in BRAZOS] or ["defecto"]
    por_brazo, todas = {}, []
    for br in brazos:
        ctx.log(f"   · auditoria_app · {ctx.modelo} · brazo {br} · {len(casos)} tareas")
        r = await asyncio.to_thread(ejecutar_brazo, ctx.modelo, base, casos, br, log=ctx.log)
        if r["calentamiento"].get("estado") != "done":
            return no_disponible(b, ctx, f"el modelo no respondió al calentamiento por la ruta del agente: {str(r['calentamiento'].get('error') or r['calentamiento'].get('estado'))[:160]}")
        por_brazo[br] = {"calentamiento": r["calentamiento"], **agregar(r["filas"]), "filas": r["filas"]}
        todas += r["filas"]
    principal = por_brazo[brazos[0]]
    filas = [{"id": f["id"], "ok": f["ok"], "brazo": f["brazo"], "categoria": f["categoria"]} for f in principal["filas"]]
    sub = {"brazo_principal": brazos[0], "brazos": {k: {kk: vv for kk, vv in v.items() if kk != "filas"} for k, v in por_brazo.items()},
           "filas_por_tarea": {k: v["filas"] for k, v in por_brazo.items()}, "banco": {"version": bd["version"], "huella": huella(bd), "tareas": len(casos)}}
    avisos = ["Cada tarea pasa por la ruta real /api/agent/jobs (datos y espacio de trabajo temporales); no se usan los del usuario.",
              "La primera ronda de cada brazo es un calentamiento descartado (carga en frío del modelo).",
              "Pocas tareas escritas a mano, una pasada y el muestreo propio de la app (no determinista): sirve para comparar configuraciones, no como tasa de éxito en el mundo real."]
    cal = principal["calentamiento"]
    if cal.get("estado") != "done":
        avisos.append(f"El calentamiento no terminó bien ({cal}): revisa que el modelo exista y soporte herramientas.")
    return resultado(b, ctx, filas, [], t0, sub=sub, avisos=avisos,
                     meta={"dataset": "auditoria_app_casos", "commit": "andromeda", "revision": f"v{bd['version']}", "huella": huella(bd)})


registrar(Benchmark("auditoria_app", "Auditoría real de la app: tareas de agente (herramientas, tokens, latencia)", "andromeda", "agente",
                    "tareas resueltas", "POST /api/agent/jobs en proceso con Ollama real; comprobaciones deterministas; brazos: defecto / sin_enrutador / estructurado",
                    {"rapido": 8, "estandar": 15, "completo": 15}, 45, en_rapido=False, opcional=True, requiere=(), ejecutar=run))
