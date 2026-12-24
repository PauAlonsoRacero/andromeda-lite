"""ADV-DIAG · Informe de «Diagnóstico avanzado», pensado para pegárselo a Claude y que proponga cambios concretos en Andromeda Lite.

Estructura: contexto del producto → cómo leer el informe → hallazgos priorizados (con ID) → datos por sección → lo que falta medir →
anexo JSON con los datos crudos. Solo metadatos: nunca prompts de usuario, respuestas, archivos, rutas personales ni tokens.
"""
from __future__ import annotations

import json
import time

from . import suites as S

SECTIONS = {
    "findings": "Hallazgos abiertos (priorizados, con evidencia y propuesta)",
    "env": "Entorno: versión, sistema, Ollama, memoria y latencia de la API",
    "usage": "Uso real por modelo (conversaciones del agente)",
    "tests_llm": "Pruebas de LLM (resultados por batería)",
    "tests_andromeda": "Pruebas de Andromeda de extremo a extremo (por la API de chat de Lite)",
    "tests_embed": "Pruebas de embeddings",
    "api": "Pruebas de la API de Lite (latencia por ruta y bloqueo)",
    "errors": "Errores registrados (24 h)",
    "lite_config": "Ajustes de Lite que afectan a los modelos",
    "raw": "Anexo con los datos crudos en JSON (para análisis)",
}

SEV = {"alta": 0, "media": 1, "baja": 2}


def _detail_blocks(rows: list[dict], kind: str) -> list[str]:
    """Detalle que necesita quien analiza: respuestas de los fallos (para descartar falsos fallos de la puntuación automática),
    calibración de contexto, precisión del RAG real y decisiones del enrutador."""
    L: list[str] = []
    ladder = [(x["model"], c) for x in rows if x["suite"] == "ctx_ladder" for c in x.get("cases") or []]
    if ladder:
        L += ["", "**Calibración de contexto** (dato escondido al 62 % del texto):", "",
              "| Modelo | Caso | num_ctx pedido | Ventana cargada | VRAM GB | Tamaño GB | Primer token p50 | Encontrado |", "|---|---|---|---|---|---|---|---|"]
        for m, c in ladder:
            L.append(f"| {m} | {c['case']} | {c.get('num_ctx') or '—'} | {c.get('context_length') or '—'} | {_f(c.get('vram_gb'), 2)} | {_f(c.get('size_gb'), 2)} | "
                     f"{_f(c.get('ttft_p50'), 0, ' ms')} | {c['passed']}/{c['graded']} |")
    rag = [(x["model"], c) for x in rows if x["suite"] == "rag_lite" for c in x.get("cases") or []]
    if rag:
        L += ["", "**RAG de Andromeda** (índice BM25 y bloque de documentos reales de Lite):", "",
              "| Modelo | Caso | Documento esperado | Recuperados | Ruido | Correctas |", "|---|---|---|---|---|---|"]
        for m, c in rag:
            L.append(f"| {m} | {c['case']} | {c.get('rag_expected') or '—'} | {', '.join(c.get('rag_retrieved') or []) or '—'} | {c.get('rag_noise', '—')} | {c['passed']}/{c['graded']} |")
    route = [(x["model"], c) for x in rows if x["suite"] == "a_routing" for c in x.get("cases") or []]
    if route:
        L += ["", "**Enrutador de Lite** (sin forzar modelo):", "", "| Caso | Modelo elegido | Gama | Complejidad | Primer token p50 | Total p50 |", "|---|---|---|---|---|---|"]
        for _m, c in route:
            L.append(f"| {c['case']} | {c.get('model_used') or '—'} | {c.get('power_tier') if c.get('power_tier') is not None else '—'} | "
                     f"{c.get('complexity') if c.get('complexity') is not None else '—'} | {_f(c.get('ttft_p50'), 0, ' ms')} | {_f(c.get('total_p50'), 0, ' ms')} |")
    if kind == "lite":
        basics = [x for x in rows if x["suite"] == "a_basics" and x.get("prompt_tokens_p50")]
        for x in basics:
            L.append(f"\nTokens de entrada que añade Andromeda por turno (p50, prompt de sistema y bloques): {x['prompt_tokens_p50']} con {x['model']}.")
    fails = [(x["model"], x["suite"], f) for x in rows for f in x.get("fail_samples") or [] if f.get("answer")]
    if fails:
        L += ["", "**Respuestas de los fallos** (compruébalas: la puntuación es automática):", ""]
        for m, suite, f in fails[:12]:
            ans = f["answer"].replace("```", "ʼʼʼ").strip()
            L += [f"- {m} · {suite}/{f['case']} · {f['detail']}", "  ```", "  " + ans.replace("\n", "\n  ")[:300], "  ```"]
    return L + [""] if L else []


def _f(v, nd=1, unit=""):
    if v is None:
        return "—"
    return f"{v:.{nd}f}{unit}" if isinstance(v, float) else f"{v}{unit}"


def _pct(v):
    return "—" if v is None else f"{v:.0%}"


def build_markdown(d: dict, note: str = "") -> str:
    secs = d["sections"]
    st = d.get("status") or {}
    L: list[str] = []
    L += ["# Andromeda Lite · Informe de diagnóstico avanzado", "",
          f"Generado: {time.strftime('%Y-%m-%d %H:%M', time.localtime(d['generated']))} · Secciones: {', '.join(secs)}"
          + (f" · Periodo: {time.strftime('%Y-%m-%d', time.localtime(d['since']))} → {time.strftime('%Y-%m-%d', time.localtime(d['until'])) if d.get('until') else 'hoy'}" if d.get("since") else " · Periodo: sin filtro de fecha"), ""]
    L += ["## Contexto para quien lo analice", "",
          "Andromeda Lite es una app de escritorio de IA local (FastAPI + SolidJS + Ollama, empaquetada con PyInstaller y pywebview) para macOS y Windows. "
          "Solo hay un LLM cargado a la vez; el enrutador elige el modelo según la gama de potencia del equipo. Los modelos de embeddings alimentan la memoria y el RAG. "
          "Tiene modo chat, modo agente con herramientas y Andromeda Code.", "",
          "**Cómo usar este informe**: cada hallazgo tiene un ID (`b-…`, `d-…`), evidencia medida en este equipo y una propuesta. "
          "Prioriza por severidad, comprueba la evidencia con los datos de las secciones y el anexo, y propone cambios concretos en el código o en la configuración de Lite "
          "(prompt de sistema, enrutador por gama, num_ctx, umbrales de memoria, troceado del RAG, herramientas). Distingue entre lo que se ha medido y lo que se deduce.", ""]
    if note:
        L += ["**Nota del usuario**: " + note.replace("\n", " "), ""]

    if "findings" in secs:
        fs = [f for f in d.get("findings") or [] if f.get("state") not in ("DESCARTADO", "RESUELTO")]
        fs.sort(key=lambda f: (SEV.get(f.get("severity"), 1), f.get("area") or ""))
        L += [f"## Hallazgos abiertos ({len(fs)})", ""]
        if not fs:
            L += ["No hay hallazgos abiertos con los datos disponibles.", ""]
        else:
            L += ["| # | Severidad | Área | Hallazgo | ID |", "|---|---|---|---|---|"]
            for i, f in enumerate(fs, 1):
                L.append(f"| {i} | {f['severity']} | {f.get('area') or '—'} | {f['title']} | `{f['id']}` |")
            L.append("")
            for i, f in enumerate(fs, 1):
                L += [f"### {i}. {f['title']}", f"- **ID**: `{f['id']}` · **severidad**: {f['severity']} · **estado**: {f.get('state', 'NUEVO')} · **fuente**: {f['source']}",
                      f"- **Evidencia**: {f.get('evidence') or '—'}", f"- **Propuesta**: {f.get('proposal') or '—'}", ""]

    if "env" in secs and st:
        lt, ol, mem = st.get("lite") or {}, st.get("ollama") or {}, st.get("memory") or {}
        api = lt.get("api_health_ms") or {}
        L += ["## Entorno", "",
              f"- Lite: {lt.get('version') or '?'} · {lt.get('os')}" + (f" · en marcha {lt['uptime_s'] / 3600:.1f} h" if lt.get("uptime_s") else ""),
              f"- Ollama: {('v' + str(ol.get('version'))) if ol.get('reachable') else 'no responde'} · cargados: "
              + (", ".join(f"{m['name']} ({m['vram_gb']} GB VRAM de {m['size_gb']} GB)" for m in ol.get("loaded") or []) or "ninguno"),
              f"- Memoria: {_f(mem.get('used_gb'))} de {_f(mem.get('total_gb'))} GB en uso · CPU {_f(mem.get('cpu_pct'), 0)} %",
              f"- API /api/health (15 min): p50 {_f(api.get('p50'))} ms · p95 {_f(api.get('p95'))} ms · N={api.get('n')}",
              "- Prueba automática: " + (f"{st['selftest']['ok']}/{st['selftest']['total']} correctas (del {time.strftime('%Y-%m-%d', time.localtime(st['selftest']['ts']))}"
                                         + (", antigua: vuelve a pasarla en Diagnóstico → Básico" if time.time() - (st['selftest'].get('ts') or 0) > 7 * 86400 else "") + ")"
                                         if (st.get("selftest") or {}).get("total") else "sin informe guardado"), ""]

    if "usage" in secs:
        u = d.get("usage") or {}
        desde = time.strftime('%Y-%m-%d %H:%M', time.localtime(u.get("since") or d["generated"]))
        L += [f"## Uso real por modelo (desde {desde} hasta ahora, {u.get('turnos') if u.get('turnos') is not None else '—'} turnos del agente)", ""]
        cs = u.get("chat_session")
        if cs:
            L += [f"Chat desde que se abrió la app (en memoria; incluye las pruebas de Andromeda si se hicieron): {cs.get('total_requests')} turnos · "
                  f"latencia p50 {_f(cs.get('p50_latency_ms'), 0)} ms · p95 {_f(cs.get('p95_latency_ms'), 0)} ms · primer token medio {_f(cs.get('avg_ttft_ms'), 0)} ms · "
                  f"éxito {_f(cs.get('success_rate_pct'))} % · degradados {_f(cs.get('degradation_rate_pct'))} %", ""]
        if not u.get("modelos"):
            L += [u.get("error") or "Sin turnos del agente en este periodo.", ""]
        else:
            L += ["| Modelo | Turnos | Tiempo p50 s | p95 s | tok/s | Herram. fallidas | Herramientas que fallan | Cancelados | Errores del modelo |",
                  "|---|---|---|---|---|---|---|---|---|"]
            for name, m in sorted(u["modelos"].items(), key=lambda kv: -kv[1]["turnos"]):
                tools = ", ".join(f"{k}×{v}" for k, v in (m.get("herr_con_fallos") or {}).items()) or "—"
                L.append(f"| {name} | {m['turnos']} | {_f(m['pared_s_p50'])} | {_f(m['pared_s_p95'])} | {_f(m['tok_s_gen'])} | {_pct(m.get('herr_fallidas_pct'))} "
                         f"({m['herr_fallidas']}/{m['llamadas_herramienta']}) | {tools} | {_pct(m.get('cancelados_pct'))} | {_pct(m.get('llm_fallidas_pct'))} |")
            q = ((u.get("calidad") or {}).get("overall") or {}) if isinstance(u.get("calidad"), dict) else {}
            if q.get("n"):
                L.append(f"\nValoraciones del usuario: {q['up']} 👍 · {q['down']} 👎" + (f" · {q['rate']} % positivas (IC95 {q['ci'][0]}–{q['ci'][1]} %)" if q.get("enough") and q.get("ci") else " · pocas para una nota fiable"))
            L.append("")

    for kind, sec, title in (("llm", "tests_llm", "Pruebas de LLM"), ("lite", "tests_andromeda", "Pruebas de Andromeda de extremo a extremo"),
                             ("embed", "tests_embed", "Pruebas de embeddings")):
        if sec not in secs:
            continue
        L += [f"## {title}", ""]
        runs = [r for r in d.get("runs") or [] if any(x["kind"] == kind for x in r["summary"])]
        if not runs:
            L += ["No hay pruebas de este tipo seleccionadas o completadas.", ""]
            continue
        for r in runs:
            cfg = r["config"]
            L += [f"### Prueba `{r['id']}` · {r['state']} · nivel {cfg.get('level')} · {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['created']))}", ""]
            rows = [x for x in r["summary"] if x["kind"] == kind]
            suites = {"llm": S.LLM_SUITES, "lite": S.LITE_SUITES}.get(kind, S.EMBED_SUITES)
            if kind == "lite":
                L += ["Pasan por `POST /api/chat` de Lite en incógnito (prompt de sistema, enrutador y opciones reales). Primer token "
                      + ("medido en el cliente." if any((c.get("model_used") is not None) for x in rows for c in x.get("cases") or []) else "según Lite."), ""]
            if kind in ("llm", "lite"):
                L += ["| Modelo | Batería | Acierto | Evaluados | Sin evaluar | Primer token p50 | tok/s p50 | Carga en frío | Fallos |", "|---|---|---|---|---|---|---|---|---|"]
                for x in rows:
                    L.append(f"| {x['model']} | {suites.get(x['suite'], {}).get('name', x['suite'])} | {_pct(x['rate'])} | {x['passed']}/{x['graded']} | {x['errors']} | "
                             f"{_f(x['ttft_p50'], 0, ' ms')} | {_f(x['tok_s_p50'])} | {_f((x['load_ms'] or 0) / 1000 if x['load_ms'] else None, 1, ' s')} | "
                             f"{'; '.join(x['fails'][:2]) or ('; '.join(x['error_samples'][:1]) if x['error_samples'] else '—')} |")
                L += _detail_blocks(rows, kind)
            else:
                L += ["| Modelo | Batería | Resultado | Detalle |", "|---|---|---|---|"]
                for x in rows:
                    ex = x["extra"]
                    det = {"e_retrieval": lambda e: f"recall@1 {_pct(e.get('recall1'))}, recall@3 {_pct(e.get('recall3'))}, MRR {_f(e.get('mrr'), 2)}",
                           "e_crosslang": lambda e: f"recall@1 {_pct(e.get('recall1'))}, MRR {_f(e.get('mrr'), 2)}",
                           "e_separation": lambda e: f"margen {_f(e.get('margin'), 2)} · umbral sugerido {e.get('suggested_threshold')}",
                           "e_long": lambda e: f"similitud corto {_f(e.get('short'), 2)} / largo {_f(e.get('long'), 2)}",
                           "e_speed": lambda e: f"dimensión {e.get('dim')} · {_f(x['tok_s_p50'])} textos/s · carga {_f((x['load_ms'] or 0) / 1000, 1)} s",
                           "e_noise": lambda e: f"recall@1 con erratas {_pct(e.get('recall1_noisy'))}" + (f" · fallos: {', '.join(e.get('misses') or [])}" if e.get("misses") else ""),
                           "e_chunking": lambda e: " · ".join(f"{k} car. {_pct(v.get('recall1'))}" for k, v in (e.get("by_size") or {}).items())
                           + f" · mejor {e.get('best_chunk_chars')} (Lite usa {e.get('lite_chunk_chars')})"}.get(x["suite"], lambda e: "")(ex)
                    L.append(f"| {x['model']} | {suites.get(x['suite'], {}).get('name', x['suite'])} | {_pct(x['rate']) if x['rate'] is not None else ('error' if x['errors'] else '—')} | {det or '; '.join(x['error_samples'])} |")
            L.append("")

    if "api" in secs:
        at = d.get("app_tests") or {}
        L += ["## Pruebas de la API de Lite", ""]
        sw = at.get("sweep")
        if sw:
            L += ["| Ruta | Pesada | Respuestas | N ok | p50 ms | máx ms |", "|---|---|---|---|---|---|"]
            for row in sw.get("rows", []):
                L.append(f"| {row['route']} | {'sí' if row['heavy'] else 'no'} | {', '.join(f'{k}×{v}' for k, v in row['codes'].items())} | {row['n_ok']} | {_f(row['p50'])} | {_f(row['max'])} |")
        else:
            L.append("Latencia por ruta: no medida.")
        bl = at.get("blocking")
        L += ["", "Bloqueo bajo carga: " + (f"/api/health p50 {_f(bl.get('base_p50'))} ms en reposo → {_f(bl.get('load_p50'))} ms con rutas pesadas en paralelo" if bl else "no medido."), ""]

    if "errors" in secs:
        e = (st or {}).get("errors_24h") or {}
        L += ["## Errores registrados (24 h)", ""]
        if not e.get("available"):
            L += ["Registro de diagnóstico no disponible.", ""]
        else:
            L += [f"Total: {e.get('count')} · por categoría: " + (", ".join(f"{k} {v}" for k, v in (e.get("by_category") or {}).items()) or "ninguno")]
            for x in e.get("last") or []:
                L.append(f"- [{x['category']}] {x['event']}")
            L.append("")

    if "lite_config" in secs:
        L += ["## Ajustes de Lite que afectan a los modelos", "", "```json", json.dumps(d.get("lite_config") or {}, ensure_ascii=False, indent=1), "```", ""]

    L += ["## Lo que este informe no cubre", "",
          "- La calidad de las respuestas en tus chats reales, salvo las valoraciones 👍/👎 que hayas dado.",
          "- Tiempos dentro de la interfaz (WKWebView): solo se mide el backend.",
          "- Las pruebas usan casos fijos y puntuación automática; un fallo aislado con N bajo puede ser ruido: mira «Evaluados».", ""]

    if "raw" in secs:
        raw = {k: v for k, v in d.items() if k != "sections"}
        for r in raw.get("runs") or []:
            r.pop("trials", None)
        L += ["## Anexo · datos crudos", "", "```json", json.dumps(raw, ensure_ascii=False, default=str)[:200_000], "```", ""]
    return "\n".join(L)
