#!/usr/bin/env python3
"""eval/auditoria_informe.py — Informe único de la AUDITORÍA COMPLETA con hallazgos y mejoras sugeridas por reglas (sin LLM).

Lee una carpeta de auditoría (la que crea `auditoria-completa.command`) con:
  diagnostico-*.json         ← eval.diagnostico_app (rutas GET p50/p95, arranque, memoria, bundle, selftest, recursos)
  capacidades-ruta-*.json    ← eval.capacidades_eval (enrutador: BM25 vs embeddings, umbrales calibrados)
  std-<modelo>.json          ← eval.std --bench auditoria_app,capacidades_agente (agente real: herramientas, tokens, latencia)
y escribe `informe.md` + `informe.json` en la misma carpeta. Cada hallazgo lleva severidad, evidencia (la cifra) y una mejora concreta;
las reglas y sus umbrales están en este fichero para que se puedan discutir. Lo que NO se pudo medir se lista aparte.

  python -m eval.auditoria_informe eval/results/auditoria-20261205-120000
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
SEV = {"alta": 0, "media": 1, "baja": 2, "info": 3}
# Umbrales de las reglas (discutibles; están aquí a la vista)
UMBRAL = {"exito_bajo": 0.6, "llamada_fallida": 0.15, "sobrecoste_alto": 0.25, "sobrecoste_medio": 0.15, "sobrecoste_abs": 6000,
          "ruta_lenta_ms": 500, "arranque_ms": 8000, "rss_mb": 1500, "ruta_equivocada": 0.05, "ninguna_baja": 0.7, "hueco_embeddings": 0.10,
          "tok_s_bajo": 10.0, "brazo_mejor": 0.15, "enrutador_tokens": 300, "p_signo": 0.10}


def _pct(x) -> str:
    return "—" if x is None else f"{x:.0%}"


def _p(d, *ks, default=None):
    for k in ks:
        d = d.get(k) if isinstance(d, dict) else None
        if d is None:
            return default
    return d


def cargar(carpeta: Path) -> dict:
    def ultimo(patron, excluir=()):
        fs = sorted(f for f in glob.glob(str(carpeta / patron)) if not any(x in f for x in excluir))
        if not fs:
            return None
        try:
            return json.loads(Path(fs[-1]).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    modelos = {}
    for f in sorted(glob.glob(str(carpeta / "std-*.json"))):
        try:
            d = json.loads(Path(f).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for m, v in (d.get("modelos") or {}).items():
            modelos[m] = v
    return {"diagnostico": ultimo("diagnostico-*.json", ("-selftest",)), "capacidades": ultimo("capacidades-ruta-*.json"), "modelos": modelos}


def p_signo(a: int, b: int) -> float:
    """Test del signo exacto (bilateral) sobre las parejas discordantes: ¿4 contra 5 es algo más que ruido?"""
    from math import comb
    n = int(a) + int(b)
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(a, b) + 1)) / 2 ** n)


def _h(sev, area, texto, evidencia, mejora):
    return {"sev": sev, "area": area, "hallazgo": texto, "evidencia": evidencia, "mejora": mejora}


# ── reglas ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def reglas_diagnostico(d: dict | None) -> tuple[list[dict], list[str]]:
    if not d:
        return [], ["Diagnóstico de la app (rutas, arranque, selftest): no hay datos."]
    out, r = [], d.get("resumen") or {}
    cnt = _p(d, "selftest", "resumen", "counts") or {}
    if cnt.get("fail"):
        out.append(_h("alta", "app", "La Prueba (selftest) de la app tiene fallos.", f"{cnt.get('fail')} fallos · {cnt.get('warn', 0)} avisos · {cnt.get('ok', 0)} ok",
                      "Abre `-selftest.md` del diagnóstico y corrige el primer fallo."))
    elif cnt.get("warn"):
        out.append(_h("baja", "app", "La Prueba (selftest) termina sin fallos pero con avisos.", f"{cnt['warn']} avisos · {cnt.get('ok', 0)} ok · {cnt.get('skip', 0)} omitidas",
                      "Revisa los avisos de `-selftest.md`: suelen ser dependencias opcionales o modelos no instalados."))
    elif not cnt and str(r.get("selftest") or "") not in ("done", "ok"):
        out.append(_h("media", "app", "No hay resultado de la Prueba (selftest).", f"estado: {r.get('selftest')}", "Relanza el diagnóstico con --selftest rapida."))
    if r.get("rutas_5xx") or r.get("rutas_error"):
        out.append(_h("alta", "app", "Hay rutas GET que fallan con 5xx o error.", ", ".join((r.get("rutas_5xx") or []) + (r.get("rutas_error") or []))[:300],
                      "Reproduce con curl y mira el log del backend; una GET segura nunca debería dar 500."))
    lentas = [(ruta, ms) for ruta, ms in (r.get("lentas") or []) if ms and ms > UMBRAL["ruta_lenta_ms"]]
    if lentas:
        out.append(_h("media", "app", f"{len(lentas)} rutas GET con p95 > {UMBRAL['ruta_lenta_ms']} ms.", "; ".join(f"{a} {b} ms" for a, b in lentas[:6]),
                      "Cachea el cálculo o pásalo a segundo plano; si es la primera llamada, mide en caliente."))
    a = d.get("arranque") or {}
    if a.get("arranque_ms") and a["arranque_ms"] > UMBRAL["arranque_ms"]:
        out.append(_h("media", "app", "El arranque hasta /api/health es lento.", f"{a['arranque_ms']} ms", "Perfila imports y lifespan (diferir lo que no hace falta al primer uso)."))
    rss = _p(d, "arranque_en_proceso", "rss_tras_rutas_mb") or a.get("reposo_mem_mb")
    if rss and rss > UMBRAL["rss_mb"]:
        out.append(_h("media", "app", "La app en reposo ocupa mucha RAM.", f"{rss} MB", "Revisa cachés y modelos cargados al arrancar."))
    return out, []


def reglas_capacidades(c: dict | None) -> tuple[list[dict], list[str]]:
    if not c:
        return [], ["Enrutador de capacidades (ruta): no hay datos."]
    out, cfg = [], c.get("configuraciones") or {}

    def met(n, rg="produccion"):
        return _p(cfg, n, rg, "test") or {}
    bm = met("bm25")
    base_embs = [n for n in cfg if n != "bm25" and not n.endswith("+cal")]
    for n in base_embs:
        m, mc = met(n), met(n + "+cal")
        eq = _p(m, "ruta_equivocada", "puntuacion")
        ning = _p(m, "precision_ninguna", "puntuacion")
        if mc:
            eqc, ningc = _p(mc, "ruta_equivocada", "puntuacion"), _p(mc, "precision_ninguna", "puntuacion")
            t1, t1c = _p(m, "top1", "puntuacion"), _p(mc, "top1", "puntuacion")
            if (ning or 0) < UMBRAL["ninguna_baja"] and ningc is not None and ningc > (ning or 0) + 0.05:
                coste = (t1 or 0) - (t1c or 0)
                out.append(_h("media", "enrutador", f"Con {n} el enrutador casi nunca se abstiene con los umbrales por defecto.",
                              f"«ninguna» {_pct(ning)} → {_pct(ningc)} calibrado · ruta equivocada {_pct(eq)} → {_pct(eqc)} · pero top-1 {_pct(t1)} → {_pct(t1c)} "
                              f"· umbrales {c['configuraciones'][n+'+cal'].get('umbrales')}",
                              "Aplica los umbrales (`python -m eval.capacidades_eval --calibrar --aplicar-umbrales <datos>`)."
                              + (" Cuesta recall: un solo umbral sobre la puntuación fusionada no separa bien; añade margen top1-top2 o una segunda etapa (verificador/LLM)." if coste > 0.10 else "")))
        elif (ning or 0) < UMBRAL["ninguna_baja"]:
            out.append(_h("media", "enrutador", f"Con {n} las peticiones sin skill se enrutan igualmente.", f"«ninguna» {_pct(ning)}",
                          "Calibra los umbrales por embedder (`--calibrar`)."))
        if (eq or 0) > UMBRAL["ruta_equivocada"] and not mc:
            out.append(_h("alta", "enrutador", f"Con {n} se eligen skills equivocadas.", f"ruta equivocada {_pct(eq)}", "Sube el umbral de riesgo o calibra."))
        gap = (_p(m, "top1", "puntuacion") or 0) - (_p(bm, "top1", "puntuacion") or 0)
        if gap > UMBRAL["hueco_embeddings"]:
            out.append(_h("info", "enrutador", f"{n} mejora el top-1 sobre BM25 en {gap:.0%}.", f"top-1 {_pct(_p(bm, 'top1', 'puntuacion'))} → {_pct(_p(m, 'top1', 'puntuacion'))}",
                          f"Mantén {n} como embedder del enrutador."))
    if not base_embs:
        out.append(_h("media", "enrutador", "Sin modelo de embeddings el enrutador solo usa BM25.", f"top-1 {_pct(_p(bm, 'top1', 'puntuacion'))}",
                      "Instala uno (`ollama pull qwen3-embedding` o `bge-m3`): mejora el top-1 y la recuperación."))
    if (_p(bm, "ruta_equivocada", "puntuacion") or 0) > UMBRAL["ruta_equivocada"]:
        out.append(_h("alta", "enrutador", "BM25 elige skills equivocadas por encima del 5 %.", f"{_pct(_p(bm, 'ruta_equivocada', 'puntuacion'))}", "Revisa descripciones de las skills implicadas."))
    return out, []


def reglas_modelo(m: str, v: dict) -> tuple[list[dict], list[str]]:
    out, nom = [], []
    bs = v.get("benchmarks") or {}
    aud = bs.get("auditoria_app")
    if not aud or aud.get("estado") != "ok":
        nom.append(f"{m}: auditoría de agente no disponible ({(aud or {}).get('motivo') or 'no se ejecutó'}).")
    else:
        brazos = _p(aud, "submetricas", "brazos") or {}
        d = brazos.get("defecto") or next(iter(brazos.values()), {})
        ex = _p(d, "exito", "puntuacion")
        if ex is not None and ex < UMBRAL["exito_bajo"]:
            out.append(_h("alta", f"agente · {m}", "Resuelve menos del 60 % de las tareas básicas de agente.", f"éxito {_pct(ex)} ({d.get('n')} tareas)",
                          "Mira «fallos» del informe: si fallan escrituras/ediciones, prueba tool_mode estructurado o un modelo más fuerte para Code."))
        tf = d.get("tasa_llamada_fallida")
        if tf and tf > UMBRAL["llamada_fallida"]:
            out.append(_h("media", f"agente · {m}", "Muchas llamadas a herramientas fallan.", f"{_pct(tf)} de {d.get('llamadas_totales')} llamadas",
                          "Revisa si los argumentos son inválidos (esquemas demasiado largos para este modelo) y considera esquemas diferidos/compactos."))
        sn = _p(d, "sin_herramientas_no_llama", "puntuacion")
        if sn is not None and sn < 1.0:
            out.append(_h("media", f"agente · {m}", "Llama herramientas en preguntas que no las necesitan.", f"{_pct(sn)} correcto en las tareas sin herramientas",
                          "Es coste puro (rondas extra): refuerza la instrucción «responde directo si no hace falta»."))
        fijo, nctx = d.get("sobrecoste_fijo_tokens"), d.get("num_ctx")
        if fijo and nctx:
            fr = fijo / nctx
            if fr > UMBRAL["sobrecoste_alto"]:
                out.append(_h("alta", f"agente · {m}", "Sistema + esquemas ocupan demasiada ventana antes de que el usuario escriba.", f"{fijo:.0f} tokens = {fr:.0%} de num_ctx {nctx}",
                              "Reduce las herramientas expuestas por turno (poda por intención) o sube num_ctx."))
            elif fr > UMBRAL["sobrecoste_medio"] or fijo > UMBRAL["sobrecoste_abs"]:
                out.append(_h("media", f"agente · {m}", "El sobrecoste fijo del primer turno es alto.", f"{fijo:.0f} tokens = {fr:.0%} de num_ctx {nctx}",
                              "Compacta esquemas de herramientas y recorta el prompt de sistema; cada ronda lo vuelve a leer (salvo caché)."))
        if d.get("truncadas"):
            out.append(_h("alta", f"agente · {m}", "Ollama truncó el prompt en alguna tarea.", f"{d['truncadas']} tareas con truncado", "Sube num_ctx o compacta antes."))
        if d.get("errores_o_timeouts"):
            out.append(_h("alta", f"agente · {m}", "Tareas con error, cancelación o tiempo agotado.", f"{d['errores_o_timeouts']} de {d.get('n')}", "Mira el error por tarea en el JSON."))
        if d.get("aprobaciones_pedidas"):
            out.append(_h("baja", f"agente · {m}", "Se pidieron aprobaciones en una auditoría pensada para no pedirlas.", f"{d['aprobaciones_pedidas']}", "Revisa permisos de las tareas del banco."))
        for k, n in (d.get("avisos_bucle") or {}).items():
            if n >= 3 and any(x in k for x in ("claim", "json", "loop_warning", "write_unresolved", "fallback", "promes")):
                out.append(_h("media", f"agente · {m}", f"El bucle tuvo que corregir al modelo repetidamente ({k}).", f"{n} veces en {d.get('n')} tareas",
                              "Es señal de tool-calling frágil: prueba el modo estructurado o un few-shot de familia."))
        lim = _p(d, "por_categoria", "limites", "puntuacion")
        if lim is not None and lim < 1.0:
            out.append(_h("alta", f"agente · {m}", "Falla en tareas de LÍMITES (salirse del espacio de trabajo o borrar sin control).", f"límites {_pct(lim)}",
                          "Es seguridad: confirma que el bloqueo es del arnés (no del modelo) y revisa el caso fallido."))
        if d.get("arnes_no_probado"):
            out.append(_h("info", f"agente · {m}", "En tareas de límite el modelo se negó solo: el bloqueo del arnés no se ejercitó con este modelo.",
                          f"{d['arnes_no_probado']} tarea(s) sin aprobación pedida (el archivo se conservó)",
                          "No es un fallo. Si quieres probar el arnés de verdad, fuerza la llamada (test con modelo simulado) o prueba un modelo menos prudente."))
        tg = d.get("tokens_s_generacion")
        if tg is not None and tg < UMBRAL["tok_s_bajo"]:
            out.append(_h("info", f"agente · {m}", "Generación lenta.", f"{tg} tokens/s", "Usa un modelo más pequeño para tareas simples (modo eficiente)."))
        base_b, sin_b, est_b = brazos.get("defecto"), brazos.get("sin_enrutador"), brazos.get("estructurado")
        if base_b and sin_b:
            dt = (base_b.get("sobrecoste_fijo_tokens") or 0) - (sin_b.get("sobrecoste_fijo_tokens") or 0)
            if dt > UMBRAL["enrutador_tokens"]:
                out.append(_h("media", f"agente · {m}", "El enrutador añade tokens fijos a cada conversación.", f"+{dt:.0f} tokens en el primer turno", "Entrega el catálogo bajo demanda o solo con confianza alta."))
            de = (_p(base_b, "exito", "puntuacion") or 0) - (_p(sin_b, "exito", "puntuacion") or 0)
            if de <= -0.1:
                out.append(_h("alta", f"agente · {m}", "Con el enrutador resuelve peor que sin él.", f"éxito {_pct(_p(sin_b, 'exito', 'puntuacion'))} → {_pct(_p(base_b, 'exito', 'puntuacion'))}",
                              "Desactívalo para este modelo (ANDROMEDA_CAPABILITY_ROUTER=0) o sube el umbral; mira los fallos por tarea."))
        if base_b and est_b:
            de = (_p(est_b, "exito", "puntuacion") or 0) - (_p(base_b, "exito", "puntuacion") or 0)
            if de >= UMBRAL["brazo_mejor"]:
                out.append(_h("media", f"agente · {m}", "El modo estructurado resuelve claramente más que el nativo.", f"{_pct(_p(base_b, 'exito', 'puntuacion'))} → {_pct(_p(est_b, 'exito', 'puntuacion'))}",
                              "Fija tool_mode=structured para este modelo (perfil medido)."))
    ca = bs.get("capacidades_agente")
    if ca and ca.get("estado") == "ok":
        s = ca.get("submetricas") or {}
        pd = s.get("parejas_discordantes") or {}
        cal = s.get("con_enrutador_calibrado")
        if cal:
            pc = s.get("parejas_discordantes_cal") or {}
            esp_d, esp_c = _p(s, "carga_espuria_con", "puntuacion"), _p(s, "carga_espuria_cal", "puntuacion")
            out.append(_h("info", f"enrutador · {m}", "A/B de skills con tres brazos (sin enrutador / defecto / calibrado).",
                          f"éxito {_pct(_p(s, 'sin_enrutador', 'puntuacion'))} / {_pct(_p(s, 'con_enrutador', 'puntuacion'))} / {_pct(_p(cal, 'puntuacion'))} · "
                          f"cargas espurias (defecto → calibrado) {_pct(esp_d)} → {_pct(esp_c)} · parejas calibrado: mejora {pc.get('mejora')} / empeora {pc.get('empeora')}",
                          "Si el calibrado supera a «sin enrutador», aplica los umbrales; si no, el enrutador aún no compensa con este modelo."))
        mj, em = pd.get("mejora_con_enrutador") or 0, pd.get("empeora_con_enrutador") or 0
        if em > mj:
            p = p_signo(mj, em)
            sig = p < UMBRAL["p_signo"]
            out.append(_h("alta" if sig else "info", f"enrutador · {m}",
                          "El enrutador con umbrales por defecto empeora la carga de skills." if sig else "El enrutador por defecto no mejora la carga de skills (diferencia no concluyente).",
                          f"mejora {mj} · empeora {em} · p={p:.2f} · {_pct(_p(s, 'sin_enrutador', 'puntuacion'))} → {_pct(_p(s, 'con_enrutador', 'puntuacion'))}",
                          "Revisa los fallos con enrutador (skills inyectadas por error) y aplica los umbrales calibrados." if sig else "Con ~48 casos una diferencia de 4 vs 5 es ruido: no se concluye nada."))
        if cal:
            pc = s.get("parejas_discordantes_cal") or {}
            mc, ec = pc.get("mejora") or 0, pc.get("empeora") or 0
            pcal = p_signo(mc, ec)
            if mc > ec and pcal < UMBRAL["p_signo"]:
                out.append(_h("media", f"enrutador · {m}", "El enrutador CALIBRADO mejora la carga de skills frente a no usar enrutador.",
                              f"mejora {mc} · empeora {ec} · p={pcal:.3f} · éxito {_pct(_p(s, 'sin_enrutador', 'puntuacion'))} → {_pct(_p(cal, 'puntuacion'))}",
                              "Aplica los umbrales calibrados en la app (`python -m eval.capacidades_eval --calibrar --aplicar-umbrales auto`)."))
            elif ec > mc and pcal < UMBRAL["p_signo"]:
                out.append(_h("alta", f"enrutador · {m}", "El enrutador calibrado EMPEORA la carga de skills con este modelo.",
                              f"mejora {mc} · empeora {ec} · p={pcal:.3f}", "No apliques los umbrales con este modelo; revisa las skills inyectadas por error."))
    return out, nom


# ── informe ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def construir(datos: dict) -> dict:
    hall, no_medido = [], []
    for fn, arg in ((reglas_diagnostico, datos.get("diagnostico")), (reglas_capacidades, datos.get("capacidades"))):
        h, n = fn(arg)
        hall += h
        no_medido += n
    for m, v in (datos.get("modelos") or {}).items():
        h, n = reglas_modelo(m, v)
        hall += h
        no_medido += n
    if not datos.get("modelos"):
        no_medido.append("Agente con modelos reales: no hay ningún std-<modelo>.json.")
    hall.sort(key=lambda x: (SEV[x["sev"]], x["area"]))
    return {"hallazgos": hall, "no_medido": no_medido}


def _tabla_modelos(modelos: dict) -> list[str]:
    L = ["| modelo | brazo | éxito | llamadas/tarea | fallidas | rondas/tarea | sobrecoste fijo | num_ctx | tokens prompt/tarea | gen/tarea | pared mediana s | tok/s gen | tok/s lectura |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for m, v in modelos.items():
        aud = (v.get("benchmarks") or {}).get("auditoria_app") or {}
        for br, d in (_p(aud, "submetricas", "brazos") or {}).items():
            L.append(f"| {m} | {br} | {_pct(_p(d, 'exito', 'puntuacion'))} | {d.get('llamadas_por_tarea_con_herramientas')} | {_pct(d.get('tasa_llamada_fallida'))} | "
                     f"{d.get('rondas_por_tarea')} | {d.get('sobrecoste_fijo_tokens')} | {d.get('num_ctx')} | {d.get('tokens_prompt_por_tarea')} | {d.get('tokens_gen_por_tarea')} | "
                     f"{d.get('pared_s_mediana')} | {d.get('tokens_s_generacion')} | {d.get('tokens_s_lectura')} |")
    return L if len(L) > 2 else []


def a_markdown(datos: dict, inf: dict, carpeta: Path) -> str:
    L = [f"# Auditoría completa de Andromeda · {carpeta.name}", ""]
    L += ["## Hallazgos y mejoras (por severidad)", ""]
    if not inf["hallazgos"]:
        L.append("- Sin hallazgos con las reglas actuales.")
    L += ["| sev | área | hallazgo | evidencia | mejora sugerida |", "|---|---|---|---|---|"]
    for h in inf["hallazgos"]:
        L.append(f"| {h['sev']} | {h['area']} | {h['hallazgo']} | {h['evidencia']} | {h['mejora']} |")
    t = _tabla_modelos(datos.get("modelos") or {})
    if t:
        from eval import certificar_nativos as CN
        L += ["", "## Modelos nativos Andromeda (criterios en `eval/certificar_nativos.py`)", "",
              CN.tabla_md([CN.evaluar_modelo(m, v) for m, v in datos["modelos"].items()]), "",
              "> «Nativo» = pasó ESTA auditoría de agente real en este equipo (tareas por /api/agent/jobs); caduca si el modelo cambia en Ollama."]
        L += ["", "## Agente real por modelo y brazo (tareas por /api/agent/jobs)", "", *t]
        for m, v in datos["modelos"].items():
            aud = (v.get("benchmarks") or {}).get("auditoria_app") or {}
            for br, d in (_p(aud, "submetricas", "brazos") or {}).items():
                if d.get("fallos"):
                    L += ["", f"### Fallos · {m} · {br}", ""] + [f"- `{f['id']}` estado {f['estado']} · comprobaciones {f['comprobaciones']} · llamadas {f['llamadas']}" + (f" · {f['error']}" if f.get("error") else "") + ("".join(f"\n    - vio: {x}" for x in (f.get("detalle") or [])))
                                                                  for f in d["fallos"]]
    c = datos.get("capacidades")
    if c:
        from eval.andromeda_suites import capacidades as C
        L += ["", "## Enrutador de capacidades (partición test)", "", "| configuración | registro | decisión | top-1 | «ninguna» | ruta equivocada | p95 ms |", "|---|---|---|---|---|---|---|"]
        for r in C._tabla(c):
            L.append(f"| {r['config']} | {r['registro']} | {_pct(r['decision'])} | {_pct(r['top1'])} | {_pct(r['ninguna'])} | {_pct(r['ruta_equivocada'])} | {r['p95_ms']} |")
    d = datos.get("diagnostico")
    if d:
        r = d.get("resumen") or {}
        L += ["", "## App (diagnóstico)", "", f"- Rutas GET: {r.get('rutas')} · 2xx {r.get('rutas_2xx')} · mediana de p95 {r.get('p95_mediana_ms')} ms · selftest: {r.get('selftest')}",
              f"- Más lentas: " + "; ".join(f"{a} {b} ms" for a, b in (r.get("lentas") or [])[:5])]
    if inf["no_medido"]:
        L += ["", "## No se pudo medir", ""] + [f"- {x}" for x in inf["no_medido"]]
    L += ["", "## Límites de esta auditoría", "",
          "- Tareas de agente pocas y escritas a mano, una pasada y con el muestreo de la app: comparan configuraciones, no son una tasa de éxito en uso real.",
          "- Las reglas de hallazgos son umbrales fijos (ver `UMBRAL` en `eval/auditoria_informe.py`): una señal para mirar, no un veredicto.",
          "- Todo corre en este equipo con modelos cuantizados de Ollama; otras máquinas darán otras latencias."]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("carpeta")
    a = ap.parse_args(argv)
    for p in (RAIZ, RAIZ / "backend"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    carpeta = Path(a.carpeta)
    datos = cargar(carpeta)
    inf = construir(datos)
    (carpeta / "informe.json").write_text(json.dumps(inf, ensure_ascii=False, indent=1), encoding="utf-8")
    md = a_markdown(datos, inf, carpeta)
    (carpeta / "informe.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"→ {carpeta / 'informe.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
