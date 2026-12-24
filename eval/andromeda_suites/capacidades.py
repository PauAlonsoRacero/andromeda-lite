"""eval/andromeda_suites/capacidades.py — Enrutado de capacidades (skills, herramientas MCP, subagentes): ¿elige bien y ayuda al modelo?

Dos suites, las dos REPRODUCIBLES (banco fijo `datos/capacidades_casos.json` con huella, temperatura 0, sin azar):

· `capacidades_ruta` (NO depende del modelo de chat; sí del modelo de embeddings): el enrutador REAL de producción
  (`app.capabilities.agent_hook.CapabilityHub.decide`: filtros duros → BM25 + embeddings → decisión ROUTE/CLARIFY/NINGUNA) sobre las skills
  reales de `config/skills`. Se mide en dos registros — «produccion» (lo que ve el usuario: las skills pendientes de gate NO se activan
  solas) y «todas» (todas habilitadas: mide la calidad de la recuperación aparte de la política) — y con cada configuración de
  embeddings disponible: BM25 solo (base) y cada modelo de embeddings instalado en Ollama. Salida: top-1, top-3, recall@K, precisión de
  «ninguna», rutas equivocadas, latencia p50/p95, tiempo de indexado, fallos concretos y partición calibración/test (se informa test).
· `capacidades_agente` (SÍ depende del modelo): A/B con el modelo real y el bucle de herramientas: ¿carga la skill correcta con
  `use_skill` SIN el enrutador (solo catálogo) y CON él (sugerencia o skill inyectada, como en `routes/agent.py`)? Mide también las
  cargas espurias en peticiones que no necesitan skill y cuenta las parejas discordantes (qué casos mejora y cuáles empeora).

Honestidad: el banco son frases escritas a mano (pocas por skill): comparan configuraciones entre sí; no son una cifra absoluta de uso real.
"""
from __future__ import annotations

import asyncio
import json
import statistics
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from eval.andromeda_suites.comun import DATOS, herramienta, inf, llamadas, llamar, resultado
from eval.std.registry import Benchmark, registrar
from eval.std.stats import muestra_fija, resumen_binario

RAIZ = Path(__file__).resolve().parents[2]
BANCO = "capacidades_casos.json"
_CACHE_RUTA: dict = {}                       # la parte «ruta» no depende del modelo de chat: se mide UNA vez por (url, banco)


def banco() -> dict:
    return json.loads((DATOS / BANCO).read_text(encoding="utf-8"))


def _huella(b: dict) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(b["casos"], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def _registro_skills(directorio=None):
    from app.skills.loader import SkillRegistry
    reg = SkillRegistry(directorio or RAIZ / "config" / "skills")
    reg.reload()
    return reg


def _caps(reg, *, todas: bool):
    """Capacidades como las construye producción (`CapabilityHub.sync_registry`); «todas» fuerza las pendientes de gate a habilitadas."""
    from app.capabilities import registry as R
    from app.skills import policy as sp
    out = []
    for sk in reg.skills.values():
        c = R.from_skill(sk)
        if todas:
            c.enabled = True
        else:
            try:
                c.enabled = bool(sp.model_may_invoke(sk))
            except Exception:                               # noqa: BLE001
                pass
        out.append(c)
    return out


def _hub(caps, emb, tmp, umbrales: dict | None = None):
    from app.capabilities import agent_hook as ah
    h = ah.CapabilityHub(tmp)
    if umbrales:                                            # umbrales explícitos (calibración / medición con lo calibrado)
        h.dir.mkdir(parents=True, exist_ok=True)
        (h.dir / "thresholds.json").write_text(json.dumps(umbrales), encoding="utf-8")
    h.registry.sync_kind("skill", caps)
    h._emb = (time.monotonic() + 1e9, emb, "eval")          # el embebedor elegido: no se vuelve a sondear Ollama
    return h


# ── embebedores disponibles ────────────────────────────────────────────────────────────────────────────────────────────
async def embebedores(base: str | None, filtro: list[str] | None = None) -> tuple[list[dict], list[str]]:
    """[{nombre, emb, digest, dim}] de los modelos de embeddings de la lista de producción que están instalados + avisos."""
    avisos: list[str] = []
    if not base:
        return [], ["Sin URL de Ollama: solo se mide BM25."]
    try:
        from app.capabilities.embedder import ClientEmbedder
        from app.memory import embeddings as me
        instalados = await asyncio.wait_for(me.EmbedClient(base).list_installed(), 10)
    except Exception as exc:                                # noqa: BLE001
        return [], [f"No se pudo listar Ollama ({type(exc).__name__}): solo BM25."]
    out = []
    for spec in me.PRIORITY:
        nombre = next((n for n in instalados if me.base_name(n) == spec.name), None)
        if not nombre or (filtro and spec.name not in filtro):
            continue
        try:
            cli = me.EmbedClient(base, nombre)
            v = await asyncio.wait_for(cli.embed_one("prueba de embeddings", "query"), 120)
            if v is None:
                avisos.append(f"{nombre}: no devolvió vector.")
                continue
            out.append({"nombre": nombre, "digest": cli.digest_of(), "dim": len(v),
                        "emb": ClientEmbedder(cli, asyncio.get_running_loop(), dim=len(v), timeout=120.0)})
        except Exception as exc:                            # noqa: BLE001
            avisos.append(f"{nombre}: {type(exc).__name__}")
    if not out:
        avisos.append("No hay ningún modelo de embeddings de la lista instalado: solo BM25 (instala uno: ollama pull qwen3-embedding o bge-m3).")
    return out, avisos


# ── métricas ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def _p(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 1)


def metricas(filas: list[dict]) -> dict:
    pos = [f for f in filas if f["esperada"]]
    neg = [f for f in filas if not f["esperada"]]
    lat = [f["ms"] for f in filas]
    return {"n": len(filas), "n_positivos": len(pos), "n_negativos": len(neg),
            "decision_correcta": resumen_binario(f["ok"] for f in filas),
            "top1": resumen_binario(f["elegida"] == f["esperada"] for f in pos),
            "top3": resumen_binario(f["esperada"] in ([f["elegida"]] + f["alternativas"][:2]) for f in pos),
            "recall_en_candidatos": resumen_binario(f["esperada"] in f["pool"] or f["elegida"] == f["esperada"] for f in pos),
            "precision_ninguna": resumen_binario(f["elegida"] is None for f in neg),
            "ruta_equivocada": resumen_binario(f["elegida"] not in (None, f["esperada"]) for f in filas),
            "no_enruta_lo_que_debia": resumen_binario(f["elegida"] is None for f in pos),
            "latencia_ms": {"p50": _p(lat, 0.5), "p95": _p(lat, 0.95), "media": round(statistics.fmean(lat), 1) if lat else None},
            "por_variante": {v: resumen_binario(f["ok"] for f in filas if f["variante"] == v) for v in sorted({f["variante"] for f in filas})}}


PERMISIVOS = {"low": -1.0, "medium": -1.0, "high": -1.0, "destructive": -1.0}      # sin umbral: devuelve el mejor candidato y su confianza


async def _medir(casos: list[dict], caps, emb, *, todas: bool, umbrales: dict | None = None) -> tuple[list[dict], float]:
    activas = {c.id: c.enabled for c in caps}
    riesgos = {c.id: c.risk for c in caps}
    with tempfile.TemporaryDirectory(prefix="andromeda-cap-") as td:
        hub = _hub(caps, emb, td, umbrales)
        t0 = time.perf_counter()
        await hub.decide("eval", "calentamiento: construye el índice", incognito=True)     # indexado (con embeddings: llama al modelo)
        indexado = round(time.perf_counter() - t0, 2)
        filas = []
        for c in casos:
            esp = c["expected"] if c["expected"] and (todas or activas.get(c["expected"], False)) else None
            t = time.perf_counter()
            d = await hub.decide("eval", c["query"], incognito=True)
            ms = (time.perf_counter() - t) * 1000
            elegida = d.capability_id if d.outcome in ("ROUTE", "CLARIFY") else None
            filas.append({"id": c["id"], "ok": elegida == esp, "esperada": esp, "elegida": elegida, "outcome": d.outcome, "k": d.k,
                          "alternativas": list(d.alternatives or []), "pool": list(d.pool or []), "ms": round(ms, 2), "motivo": d.reason[:160],
                          "variante": c.get("variante", ""), "particion": c.get("partition", "test"), "query": c["query"],
                          "entrega": d.delivery_mode, "confianza": d.confidence, "margen": getattr(d, "margin", 1.0), "riesgo": riesgos.get(d.capability_id or "", "low")})
        return filas, indexado


# ── calibración de umbrales por embedder ───────────────────────────────────────────────────────────────────────────────
def _escala(base: float) -> dict:
    """Umbral por riesgo a partir de un punto base (conserva la forma de RISK_THRESHOLDS: low < medium < high < destructive)."""
    from app.capabilities.decision import RISK_THRESHOLDS as R
    return {k: round(min(0.95, max(0.0, base + (v - R["medium"]))), 3) for k, v in R.items()}


def _con_umbrales(filas: list[dict], umbrales: dict) -> list[dict]:
    """Reaplica umbrales a filas medidas sin umbral: ROUTE cae a «ninguna» si la confianza no llega (CLARIFY se conserva)."""
    from app.capabilities.decision import MARGIN_SURE
    margen_min = float(umbrales.get("margin", 0.0) or 0.0)
    out = []
    for f in filas:
        umbral = umbrales.get(f["riesgo"], 0.4)
        ok_umbral = f["outcome"] == "CLARIFY" or f["confianza"] >= umbral
        ambigua = (f["outcome"] != "CLARIFY" and margen_min > 0 and f.get("margen", 1.0) < margen_min and f["confianza"] < umbral + MARGIN_SURE)
        elegida = f["elegida"] if (f["elegida"] and ok_umbral and not ambigua) else None
        out.append(f | {"elegida": elegida, "ok": elegida == f["esperada"]})
    return out


MARGEN_GANA_MIN = 2          # casos de calibración que debe ganar el margen para adoptarse


def calibrar_umbrales(filas: list[dict], *, objetivo_falso: float = 0.05) -> dict:
    """Barre el punto base y elige el que MAXIMIZA decisiones correctas con rutas equivocadas ≤ `objetivo_falso` (empate → el más alto,
    más prudente). Solo usa la partición de calibración. Devuelve {umbrales, base, curva, n}."""
    cal = [f for f in filas if f["particion"] == "calibration"]
    curva = []
    for i in range(0, 96):
        base = i / 100
        u = _escala(base)
        r = _con_umbrales(cal, u)
        curva.append({"base": base, "ok": sum(f["ok"] for f in r) / max(1, len(r)),
                      "equivocada": sum(1 for f in r if f["elegida"] not in (None, f["esperada"])) / max(1, len(r))})
    validos = [c for c in curva if c["equivocada"] <= objetivo_falso] or [min(curva, key=lambda c: c["equivocada"])]
    mejor = max(validos, key=lambda c: (round(c["ok"], 6), c["base"]))
    margen = 0.0
    # Margen mínimo entre 1.ª y 2.ª candidata (barrido conjunto con el punto base). Solo se adopta si gana al menos MARGEN_GANA_MIN casos
    # sobre «sin margen»: con ~40 casos de calibración un empate o una mejora de uno es ruido y el margen cuesta recall.
    if cal and any("margen" in f for f in cal):
        mejor_m = None
        for m in [x / 100 for x in range(1, 21)]:
            for i in range(0, 96):
                base = i / 100
                u = _escala(base) | {"margin": m}
                r = _con_umbrales(cal, u)
                ok, eq = sum(f["ok"] for f in r) / len(r), sum(1 for f in r if f["elegida"] not in (None, f["esperada"])) / len(r)
                if eq <= objetivo_falso and (mejor_m is None or (round(ok, 6), base, -m) > (round(mejor_m["ok"], 6), mejor_m["base"], -mejor_m["margen"])):
                    mejor_m = {"ok": ok, "eq": eq, "base": base, "margen": m}
        if mejor_m and (mejor_m["ok"] - mejor["ok"]) * len(cal) >= MARGEN_GANA_MIN - 1e-9:
            mejor, margen = {"base": mejor_m["base"], "ok": mejor_m["ok"], "equivocada": mejor_m["eq"]}, mejor_m["margen"]
    umbrales = _escala(mejor["base"]) | ({"margin": margen} if margen else {})
    return {"base": mejor["base"], "umbrales": umbrales, "margen": margen, "n": len(cal), "objetivo_falso": objetivo_falso,
            "ok_calibracion": round(mejor["ok"], 4), "equivocada_calibracion": round(mejor["equivocada"], 4),
            "curva": [c for c in curva if int(c["base"] * 100) % 5 == 0]}


async def medir_ruta(base: str | None, *, filtro_embeddings: list[str] | None = None, skills_dir=None, log=print, calibrar: bool = False) -> dict:
    """Todo lo de `capacidades_ruta` como dict (lo usa la suite y `python -m eval.capacidades_eval`)."""
    b = banco()
    casos = b["casos"]
    reg = _registro_skills(skills_dir)
    embs, avisos = await embebedores(base, filtro_embeddings)
    configs = [{"nombre": "bm25", "emb": None, "digest": None, "dim": None}] + embs
    res: dict = {"banco": {"version": b["version"], "huella": _huella(b), "casos": len(casos)}, "configuraciones": {}, "avisos": avisos,
                 "skills_en_registro": len(reg.skills)}
    for cfg in configs:
        log(f"   · capacidades_ruta: {cfg['nombre']}")
        r: dict = {"digest": cfg["digest"], "dim": cfg["dim"]}
        for reg_nombre, todas in (("produccion", False), ("todas", True)):
            filas, indexado = await _medir(casos, _caps(reg, todas=todas), cfg["emb"], todas=todas)
            test = [f for f in filas if f["particion"] == "test"]
            r[reg_nombre] = {"test": metricas(test), "calibracion": metricas([f for f in filas if f["particion"] == "calibration"]),
                             "indexado_s": indexado, "filas": filas}
            r[reg_nombre]["fallos"] = [{k: f[k] for k in ("id", "query", "esperada", "elegida", "outcome", "motivo")} for f in test if not f["ok"]][:25]
        res["configuraciones"][cfg["nombre"]] = r
        if calibrar and cfg["emb"] is not None:
            log(f"   · calibrando umbrales: {cfg['nombre']}")
            caps_p = _caps(reg, todas=False)
            filas_cal, _ = await _medir(casos, caps_p, cfg["emb"], todas=False, umbrales=PERMISIVOS)
            cal = calibrar_umbrales(filas_cal)
            rc: dict = {"digest": cfg["digest"], "dim": cfg["dim"], "umbrales": cal["umbrales"], "calibracion_info": cal,
                        "clave_embedder": cfg["emb"].key}
            for reg_nombre, todas in (("produccion", False), ("todas", True)):
                filas, indexado = await _medir(casos, _caps(reg, todas=todas), cfg["emb"], todas=todas, umbrales=cal["umbrales"])
                test = [f for f in filas if f["particion"] == "test"]
                rc[reg_nombre] = {"test": metricas(test), "calibracion": metricas([f for f in filas if f["particion"] == "calibration"]),
                                  "indexado_s": indexado, "filas": filas}
                rc[reg_nombre]["fallos"] = [{k: f[k] for k in ("id", "query", "esperada", "elegida", "outcome", "motivo")} for f in test if not f["ok"]][:25]
            res["configuraciones"][cfg["nombre"] + "+cal"] = rc
    # determinismo: la misma configuración dos veces debe dar las MISMAS decisiones
    a = res["configuraciones"]["bm25"]["produccion"]["filas"]
    filas2, _ = await _medir(casos, _caps(reg, todas=False), None, todas=False)
    res["determinista_bm25"] = [(f["id"], f["elegida"], f["outcome"]) for f in a] == [(f["id"], f["elegida"], f["outcome"]) for f in filas2]

    def clave(n):
        m = res["configuraciones"][n]["todas"]["test"]
        p = res["configuraciones"][n]["produccion"]["test"]
        return (m["top1"]["puntuacion"] or 0, p["decision_correcta"]["puntuacion"] or 0, -(m["latencia_ms"]["p95"] or 1e9))
    res["mejor"] = max(res["configuraciones"], key=clave)
    return res


def _tabla(res: dict) -> list[dict]:
    out = []
    for n, c in res["configuraciones"].items():
        for rg in ("produccion", "todas"):
            m = c[rg]["test"]
            out.append({"config": n, "registro": rg, "n": m["n"], "decision": m["decision_correcta"]["puntuacion"], "top1": m["top1"]["puntuacion"],
                        "top3": m["top3"]["puntuacion"], "recall": m["recall_en_candidatos"]["puntuacion"],
                        "ninguna": m["precision_ninguna"]["puntuacion"], "ruta_equivocada": m["ruta_equivocada"]["puntuacion"],
                        "p50_ms": m["latencia_ms"]["p50"], "p95_ms": m["latencia_ms"]["p95"], "indexado_s": c[rg]["indexado_s"]})
    return out


async def run_ruta(b, ctx) -> dict:
    t0 = time.monotonic()
    base = ctx.opciones.get("ollama_url")
    huella = _huella(banco())
    clave = (base, huella, tuple(ctx.opciones.get("embeddings") or ()))
    reutilizada = clave in _CACHE_RUTA
    if not reutilizada:
        _CACHE_RUTA[clave] = await medir_ruta(base, filtro_embeddings=list(ctx.opciones.get("embeddings") or []) or None, log=ctx.log)
    res = _CACHE_RUTA[clave]
    mejor = res["configuraciones"][res["mejor"]]["produccion"]
    filas = [{"id": f["id"], "ok": f["ok"], "esperada": f["esperada"], "elegida": f["elegida"], "outcome": f["outcome"]}
             for f in mejor["filas"] if f["particion"] == "test"]
    sub = {"mejor_configuracion": res["mejor"], "tabla": _tabla(res), "determinista_bm25": res["determinista_bm25"], "banco": res["banco"],
           "fallos_mejor_produccion": mejor["fallos"], "independiente_del_modelo": True, "reutilizada_en_esta_ejecucion": reutilizada,
           "por_configuracion": {n: {rg: {"test": c[rg]["test"], "calibracion": c[rg]["calibracion"], "indexado_s": c[rg]["indexado_s"]}
                                     for rg in ("produccion", "todas")} | {"digest": c["digest"], "dim": c["dim"]}
                                 for n, c in res["configuraciones"].items()}}
    avisos = list(res["avisos"]) + [
        "No depende del modelo de chat: es la misma cifra para todos los modelos (ejecutada una vez).",
        "«produccion» = lo que ve el usuario (las skills pendientes de gate no se activan solas → se espera «ninguna»); «todas» = calidad de recuperación.",
        "Se informa la partición TEST; la de calibración queda para ajustar umbrales. Frases escritas a mano: comparan configuraciones entre sí."]
    return resultado(b, ctx, filas, [], t0, sub=sub, avisos=avisos,
                     meta={"dataset": "capacidades_casos", "commit": "andromeda", "revision": f"v{res['banco']['version']}", "huella": res["banco"]["huella"]})


# ── A/B con el modelo real ─────────────────────────────────────────────────────────────────────────────────────────────
SISTEMA = ("Eres el asistente de Andromeda. Si una de las skills de la lista encaja con la petición, llama a la herramienta use_skill con su "
           "nombre ANTES de responder; si ninguna encaja, responde directamente sin llamar a use_skill.\n")


def _catalogo(reg) -> str:
    from app.skills import policy as sp
    lin = [f"- {s.id}: {(s.description or '')[:140].strip()}" for s in sorted(reg.skills.values(), key=lambda s: s.id) if sp.model_may_invoke(s)]
    return "Skills disponibles:\n" + "\n".join(lin)


def _herramienta_use_skill() -> dict:
    return herramienta("use_skill", "Carga las instrucciones completas de una skill por su nombre.",
                       {"name": {"type": "string", "description": "id de la skill"}}, ["name"])


def _cargadas(rep) -> list[str]:
    out = []
    for c in llamadas(rep, {"use_skill"}):
        if c["name"] == "use_skill":
            n = str((c["arguments"] or {}).get("name") or "").strip().lower().replace(" ", "-")
            if n:
                out.append(n)
    return out


async def run_agente(b, ctx) -> dict:
    from app.capabilities import agent_hook as ah
    from eval.std.runners import no_disponible
    t0 = time.monotonic()
    base = ctx.opciones.get("ollama_url")
    try:
        reg = _registro_skills(ctx.opciones.get("skills_dir"))
    except Exception as exc:                                # noqa: BLE001
        return no_disponible(b, ctx, f"no se pudieron cargar las skills: {type(exc).__name__}")
    embs, _av = await embebedores(base, list(ctx.opciones.get("embeddings") or []) or None)
    emb = embs[0] if embs else None
    caps = _caps(reg, todas=False)
    activas = {c.id.split(":", 1)[1] for c in caps if c.enabled}
    todos = [c for c in banco()["casos"] if c.get("partition") == "test"]
    casos = [c for c in todos if (not c["expected"]) or c["expected"].split(":", 1)[1] in activas]
    casos = muestra_fija(casos, ctx.n, "capacidades_agente:v1", estrato=lambda c: "neg" if not c["expected"] else "pos")
    cat, tools = _catalogo(reg), [_herramienta_use_skill()]
    filas, infs = [], []
    cal = None
    if emb:                                                  # umbrales calibrados con la partición de calibración (no con test)
        filas_cal, _ = await _medir(banco()["casos"], caps, emb["emb"], todas=False, umbrales=PERMISIVOS)
        cal = calibrar_umbrales(filas_cal)

    async def con_enrutador(hub, c, esp):
        """Brazo CON enrutador: la misma decisión y el mismo cableado que `routes/agent.py`."""
        d = await hub.decide("eval", c["query"], incognito=True)
        sd = SimpleNamespace(selected=[], budget={"max_tokens": 5000})
        hint, _res = ah.merge_into_skill_decision(sd, d, reg, max_skills=1)
        inyectada = [s.id for s in sd.selected]
        sistema = SISTEMA + cat + (("\n" + hint) if hint else "")
        if inyectada:
            sk = reg.get(inyectada[0])
            sistema += f"\n\nSkill activada «{sk.name}»:\n{(sk.body or '')[:2500]}"
        rep, dt = await llamar(ctx, [{"role": "system", "content": sistema}, {"role": "user", "content": c["query"]}], {"tools": tools})
        infs.append(inf(rep, dt))
        carg = inyectada + _cargadas(rep)
        return ((esp in carg) if esp else not carg), carg, d, bool(hint), bool(inyectada)

    with tempfile.TemporaryDirectory(prefix="andromeda-capag-") as td, tempfile.TemporaryDirectory(prefix="andromeda-capag-cal-") as td2:
        hub = _hub(caps, emb["emb"] if emb else None, td)
        hub_cal = _hub(caps, emb["emb"], td2, cal["umbrales"]) if emb else None
        for c in casos:
            esp = c["expected"].split(":", 1)[1] if c["expected"] else None
            fila = {"id": c["id"], "esperada": esp, "variante": c.get("variante", "")}
            # brazo SIN enrutador: solo catálogo + use_skill
            rep0, dt0 = await llamar(ctx, [{"role": "system", "content": SISTEMA + cat}, {"role": "user", "content": c["query"]}], {"tools": tools})
            infs.append(inf(rep0, dt0))
            carg0 = _cargadas(rep0)
            ok0 = (esp in carg0) if esp else not carg0
            ok1, carg1, d, hint1, iny1 = await con_enrutador(hub, c, esp)
            fila.update({"ok": ok1, "ok_sin_enrutador": ok0, "ok_con_enrutador": ok1, "cargadas_sin": carg0, "cargadas_con": carg1,
                         "decision": d.outcome, "entrega": d.delivery_mode, "sugerencia": hint1, "inyectada": iny1, "confianza": d.confidence})
            if hub_cal is not None:                          # brazo CON enrutador y umbrales calibrados para este embedder
                ok2, carg2, d2, _h2, iny2 = await con_enrutador(hub_cal, c, esp)
                fila.update({"ok_con_calibrado": ok2, "cargadas_cal": carg2, "decision_cal": d2.outcome, "inyectada_cal": iny2})
            filas.append(fila)
    pos = [f for f in filas if f["esperada"]]
    neg = [f for f in filas if not f["esperada"]]
    mejora = sum(1 for f in filas if f["ok_con_enrutador"] and not f["ok_sin_enrutador"])
    empeora = sum(1 for f in filas if f["ok_sin_enrutador"] and not f["ok_con_enrutador"])
    sub = {"sin_enrutador": resumen_binario(f["ok_sin_enrutador"] for f in filas),
           "con_enrutador": resumen_binario(f["ok_con_enrutador"] for f in filas),
           "carga_correcta_sin": resumen_binario(f["ok_sin_enrutador"] for f in pos),
           "carga_correcta_con": resumen_binario(f["ok_con_enrutador"] for f in pos),
           "carga_espuria_sin": resumen_binario(not f["ok_sin_enrutador"] for f in neg),
           "carga_espuria_con": resumen_binario(not f["ok_con_enrutador"] for f in neg),
           "parejas_discordantes": {"mejora_con_enrutador": mejora, "empeora_con_enrutador": empeora,
                                    "lectura": "si «mejora» no supera claramente a «empeora» el enrutador no aporta con este modelo"},
           **({"con_enrutador_calibrado": resumen_binario(f["ok_con_calibrado"] for f in filas),
               "carga_correcta_cal": resumen_binario(f["ok_con_calibrado"] for f in pos),
               "carga_espuria_cal": resumen_binario(not f["ok_con_calibrado"] for f in neg),
               "parejas_discordantes_cal": {"mejora": sum(1 for f in filas if f["ok_con_calibrado"] and not f["ok_sin_enrutador"]),
                                            "empeora": sum(1 for f in filas if f["ok_sin_enrutador"] and not f["ok_con_calibrado"])},
               "umbrales_calibrados": cal["umbrales"]} if cal else {}),
           "embebedor": emb["nombre"] if emb else "bm25", "fallos_con_enrutador": [
               {"id": f["id"], "esperada": f["esperada"], "cargadas": f["cargadas_con"], "decision": f["decision"]} for f in filas if not f["ok_con_enrutador"]][:20]}
    return resultado(b, ctx, filas, infs, t0, sub=sub,
                     meta={"dataset": "capacidades_casos(test)", "commit": "andromeda", "revision": "v1-ab", "huella": _huella(banco())},
                     avisos=["La puntuación es la del brazo CON enrutador; el brazo SIN enrutador está en submetricas para comparar.",
                             "Cada caso hace dos llamadas al modelo (sin enrutador y con él) y una tercera con los umbrales calibrados si hay embedder.",
                             "Un modelo que no llama herramientas (sin tool-calling fiable) saldrá bajo en los dos brazos: es información del modelo."])


registrar(Benchmark("capacidades_ruta", "Enrutado de capacidades: recuperación (BM25 vs embeddings)", "andromeda", "extensiones", "decisión correcta",
                    "CapabilityHub.decide real sobre las skills reales; BM25 y cada embedder instalado; registros producción/todas",
                    {"rapido": 127, "estandar": 127, "completo": 127}, 0.5, en_rapido=True, requiere=("config/skills",), ejecutar=run_ruta))
registrar(Benchmark("capacidades_agente", "Enrutado de capacidades: A/B con el modelo (use_skill)", "andromeda", "extensiones",
                    "skill correcta cargada", "mismo bucle de herramientas con y sin enrutador; cargas espurias; parejas discordantes",
                    {"rapido": 24, "estandar": 48, "completo": None}, 12, en_rapido=True, requiere=("config/skills",), ejecutar=run_agente))
