"""kv_prefix (R1): reutilización REAL de la caché KV de Ollama con la construcción de prompt de Andromeda (capa base, guía craft, esquemas de
herramientas del registro) en una conversación de 20 turnos; A/B: base vs ANDROMEDA_PREFIX_NORMALIZE=1 vs ANDROMEDA_FREEZE_CRAFT=1 (y ambas)."""
from __future__ import annotations

import json
import os
import sys
import time

from scripts.real import rt

MODULE = {"name": "kv_prefix", "needs_tools": True, "profiles": ["quick", "full"], "needs": ["ollama"], "est_minutes": {"quick": 6, "full": 40},
          "help": "20 turnos con el prompt real de Andromeda; prompt_eval_count por turno; A/B base vs NORMALIZE vs FREEZE_CRAFT; primer byte que rompe el prefijo y su coste."}

USER_TURNS = [
    "Hola, ¿puedes ayudarme a organizar mi semana de trabajo?",
    "Tengo reuniones lunes y miércoles por la mañana. ¿Cómo reparto el resto?",
    "Vale, ahora necesito crear una página web sencilla para mi tienda online de velas.",
    "Que tenga un hero con degradado y una rejilla de seis productos.",
    "Añade un carrito con JavaScript y un buscador de productos.",
    "Perfecto. Cambiando de tema: ¿qué es la caché KV de un modelo de lenguaje?",
    "Explícalo en tres frases cortas.",
    "Ahora quiero redactar un informe para mi jefe sobre las ventas del trimestre.",
    "Estructúralo con título, resumen y conclusiones.",
    "Hazlo más breve, máximo diez líneas.",
    "¿Qué día de la semana es hoy?",
    "Gracias. Ahora escribe un script de Python que cuente palabras en un archivo.",
    "Añade manejo de errores si el archivo no existe.",
    "¿Y cómo lo ejecuto desde la terminal?",
    "Cambiemos: dame ideas para un regalo de cumpleaños.",
    "Que cueste menos de 30 euros.",
    "Algo original, no libros.",
    "Resume en una frase lo que hemos hablado hasta ahora.",
    "¿Cuál fue la primera cosa que te pedí?",
    "Gracias, eso es todo por hoy.",
]
VARIANTS = {"base": {}, "normalize": {"ANDROMEDA_PREFIX_NORMALIZE": "1"}, "freeze_craft": {"ANDROMEDA_FREEZE_CRAFT": "1"},
            "normalize+freeze": {"ANDROMEDA_PREFIX_NORMALIZE": "1", "ANDROMEDA_FREEZE_CRAFT": "1"}}
WS = "/tmp/andromeda-ws"


def build_layers(model: str, conv: str, user_history: list[str], tools: list[dict]):
    """Las capas de sistema como las arma routes/agent.py: base_system_layer + guidance_for_conv (guía craft según los últimos mensajes de usuario)."""
    from app.agent.base_prompt import base_system_layer
    from app.core.craft import guidance_for_conv
    base = base_system_layer(WS, memory=True, incognito=False, model=model, project=False)
    recent = " ".join(user_history)[-1500:]
    guia = guidance_for_conv(conv, recent)
    return base, guia


def serial(tools, messages) -> tuple[str, list[tuple[str, int]]]:
    """Serialización estable del prompt (herramientas primero, como las pone Ollama en la plantilla) y offsets de cada segmento."""
    parts = [("herramientas", json.dumps(tools, ensure_ascii=False, sort_keys=False))]
    for i, m in enumerate(messages):
        parts.append((f"msg{i}:{m['role']}", f"{m['role']}: {m.get('content') or ''}"))
    out, offs, pos = [], [], 0
    for name, t in parts:
        offs.append((name, pos))
        out.append(t)
        pos += len(t.encode("utf-8")) + 1
    return "\n".join(out), offs


def segment_at(offs, byte_off):
    seg = offs[0][0]
    for name, o in offs:
        if byte_off >= o:
            seg = name
    return seg


def tools_del_agente(registry, num_ctx: int, model: str, modo: str = "auto", tmp: str = "/tmp"):
    """Esquemas de herramientas tal como los ofrece el agente (loop._schemas): completos → compactos → diferidos según quepan en TOOLS_CAP·num_ctx.
    modo: auto (misma regla del producto) | full | compact | deferred. Devuelve (esquemas, nombre)."""
    from pathlib import Path
    from app.agent import loop as L, tool_prune as tp
    full = registry.schemas("act")
    compact = registry.schemas("act", None, compact=True)
    if modo == "full":
        return full, "full"
    if modo == "compact":
        return compact, "compact"
    if modo == "deferred":
        return tp.diferir(compact, set(), mode="act")[0], "deferred"
    from app.context.meter import ContextMeter
    meter = ContextMeter(Path(tmp) / f"kv_meter_{os.getpid()}.db")
    if meter.estimate(json.dumps(full, ensure_ascii=False), model=model) <= L.TOOLS_CAP * num_ctx:
        return full, "full"
    if L.excede_para_diferir(meter.estimate(json.dumps(compact, ensure_ascii=False), model=model), num_ctx):
        return tp.diferir(compact, set(), mode="act")[0], "deferred"
    return compact, "compact"


def reuse_por_tiempo(t1_ms, t1_total, evalms, total_est):
    """Fracción (0–1) del prompt que NO hubo que re-evaluar, estimada por tiempo: 1 − prefill_del_turno / (prefill del turno 1 escalado por tokens).
    None si no hay referencia fiable (turno 1 con <50 ms de prefill = ya estaba en caché)."""
    if not t1_ms or not t1_total or not total_est:
        return None
    coste_completo = t1_ms * (total_est / t1_total)
    return max(0.0, min(1.0, 1 - evalms / coste_completo)) if coste_completo > 0 else None


def run_variant(run, env, args, model, variant, envvars, turns, rep, num_ctx, tools_all, ratio_box):
    from app.core import craft, prefix_telemetry as pt
    saved = {k: os.environ.get(k) for k in ("ANDROMEDA_PREFIX_NORMALIZE", "ANDROMEDA_FREEZE_CRAFT")}
    for k in saved:
        os.environ.pop(k, None)
    os.environ.update(envvars)
    craft.forget_frozen()
    conv = f"kvp-{model}-{variant}-{rep}"
    nonce = f"{abs(hash((model, variant, rep, time.time_ns()))) % 10**8:08d}"   # impide reutilizar la caché de otra variante
    pt.invalidate()
    env.client.unload(model)
    time.sleep(0.5 if args.fake else 2.0)
    msgs_hist: list[dict] = []
    users: list[str] = []
    prev_serial, prev_ev, rows = None, None, []
    t1_ms, t1_total = None, None                              # prefill del turno 1 (sin caché) y sus tokens: referencia de «coste completo»
    try:
        for t in range(turns):
            users.append(USER_TURNS[t % len(USER_TURNS)])
            base, guia = build_layers(model, conv, users, tools_all)
            layers = [{"role": "system", "content": f"[kvp:{nonce}] " + base}] + ([{"role": "system", "content": guia}] if guia else [])
            messages = layers + msgs_hist + [{"role": "user", "content": users[-1]}]
            tools = tools_all
            if pt.normalize_enabled():
                messages, o = pt.normalize_request(messages, {"tools": tools})
                tools = o["tools"]
            ser, offs = serial(tools, messages)
            obs = pt.observe(conv, {"herramientas": json.dumps(tools, ensure_ascii=False), "sistema": base, "skill": guia,
                                    "historial": "\n".join(f"{m['role']}: {m['content']}" for m in msgs_hist), "mensaje": users[-1]},
                             legit_changes=set())
            r = env.client.chat(model, messages, tools=tools, stream=True, options={"num_ctx": num_ctx, "num_predict": 48, "temperature": 0, "seed": args.seed},
                                keep_alive="10m", timeout=args.timeout)
            pec = r["prompt_eval_count"] or 0
            chars = len(ser)
            if t == 0 and pec:
                ratio_box[(model, variant)] = chars / pec
            cpt = ratio_box.get((model, variant)) or ratio_box.get((model, "base")) or 3.0
            total_est = chars / cpt
            # ruptura del prefijo: comparar con la petición anterior + respuesta del modelo
            brk, seg, off = None, None, None
            if prev_serial is not None:
                a, b = prev_serial.encode("utf-8"), ser.encode("utf-8")
                L = 0
                for x, y in zip(a, b, strict=False):
                    if x != y:
                        break
                    L += 1
                if L < len(a):
                    brk, off, seg = len(a) - L, L, segment_at(offs, L)
            expected_new = (chars - len(prev_serial)) / cpt if prev_serial is not None else total_est
            reuse_tok = max(0.0, min(1.0, 1 - pec / total_est)) if pec and total_est else None
            extra = (pec - expected_new) if (prev_serial is not None and pec) else 0
            evalms = (r["final"].get("prompt_eval_duration") or 0) / 1e6
            # Ollama (p. ej. gemma4) puede informar en prompt_eval_count el prompt COMPLETO aunque reutilice la caché: la señal fiable es el
            # tiempo de prefill frente al coste completo estimado (prefill del turno 1 escalado por tokens). reuse = la mayor de las dos.
            if t == 0:
                t1_ms, t1_total = (evalms if evalms >= 50 else None), total_est
            reuse_time = reuse_por_tiempo(t1_ms, t1_total, evalms, total_est) if t > 0 else None
            reuse = max([x for x in (reuse_tok, reuse_time) if x is not None], default=None)
            m = {"prompt_eval_count": pec, "total_tokens_est": total_est, "ttft_ms": r["ttft_ms"] or r["wall_ms"], "wall_ms": r["wall_ms"], "prompt_eval_ms": evalms,
                 "turno": t + 1, "tokens_nuevos_esperados": expected_new, "tokens_extra_por_ruptura": max(0.0, extra) if brk else 0.0}
            if reuse is not None and t > 0:                    # el turno 1 no puede reutilizar nada: no entra en la media
                m["reutilizacion"] = reuse * 100
            if reuse_tok is not None and t > 0:
                m["reutilizacion_tokens"] = reuse_tok * 100
            if reuse_time is not None:
                m["reutilizacion_tiempo"] = reuse_time * 100
            if brk:
                m["bytes_perdidos"] = brk
            det = None
            if brk:
                det = f"ruptura del prefijo en byte {off} (segmento {seg}); {brk} bytes (~{brk / cpt:.0f} tok) dejan de reutilizarse; telemetría: corte={obs.get('primer_corte')} evitable={obs.get('evitable')}"
            run.case(f"{model}.{variant}.r{rep}.t{t + 1:02d}", ok=(reuse is None or t == 0 or reuse >= 0.5 or brk is not None) and not r["error"], metrics=m, detail=r["error"] or det or (f"reutilización {reuse * 100:.0f} % (<50 %)" if reuse is not None and t > 0 and reuse < 0.5 else None),
                     raw={"respuesta": r["content"], "error": r["error"], "guia_craft": bool(guia), "prefix": {k: obs.get(k) for k in ("primer_corte", "evitable")}, "final": r["final"]},
                     tags={"group": f"{variant}", "model": model, "variant": variant, "turn": t + 1, "break_segment": seg})
            rows.append({"t": t + 1, "pec": pec, "total": total_est, "reuse": reuse, "ttft": m["ttft_ms"], "brk": brk, "seg": seg, "off": off, "evalms": evalms,
                         "extra": m["tokens_extra_por_ruptura"], "guia": bool(guia)})
            msgs_hist += [{"role": "user", "content": users[-1]}, {"role": "assistant", "content": r["content"] or "(sin respuesta)"}]
            prev_serial = ser                                 # la petición anterior completa (sin la respuesta del modelo)
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
    return rows


def main(argv=None) -> int:
    def extra(p):
        p.add_argument("--turns", type=int, default=None, help="turnos por conversación (quick 8, full 20)")
        p.add_argument("--tools", choices=["auto", "full", "compact", "deferred", "ambas"], default="auto",
                       help="esquemas de herramientas: auto = la regla real del agente según num_ctx (def.); full = las 43 crudas (≈7 k tokens); compact; deferred; "
                            "ambas = full y deferred (duplica el tiempo)")

    def go(run, env, args, models):
        from app.agent.registry import build_registry
        from app.context.numctx import choose_num_ctx
        reg = build_registry()
        sets = ["full", "deferred"] if args.tools == "ambas" else [args.tools]
        info_tools: dict = {}
        turns = args.turns or (8 if args.profile == "quick" else 20)
        reps = args.n or (1 if args.profile == "quick" else 2)
        variants = ["base", "normalize", "freeze_craft"] + ([] if args.profile == "quick" else ["normalize+freeze"])
        ram = rt.ram_gb() or 8.0
        resumen = {}
        ratio_box: dict = {}
        for model, tmodo in [(m, t) for m in models for t in sets]:
            try:
                sh = env.client.show(model)
            except rt.OllamaError:
                sh = {}
            dctx = next((int(v) for k, v in (sh.get("model_info") or {}).items() if str(k).endswith(".context_length") and isinstance(v, (int, float))), None) or 8192
            num_ctx = min(choose_num_ctx(model, ram, dctx).num_ctx, 32768)
            tools_all, tname = tools_del_agente(reg, num_ctx, model, tmodo, tmp=str(run.out))
            mlabel = f"{model} [{tname}]"
            info_tools[mlabel] = {"herramientas": len(tools_all), "caracteres": len(json.dumps(tools_all, ensure_ascii=False)), "num_ctx": num_ctx}
            res = {}
            for v in variants:
                rows = []
                for rep in range(reps):
                    rows += run_variant(run, env, args, model, v if len(sets) == 1 else f"{v}@{tname}", VARIANTS[v], turns, rep, num_ctx, tools_all, ratio_box)
                later = [r for r in rows if r["t"] > 1 and r["reuse"] is not None]
                brks = [r for r in rows if r["brk"]]
                res[v] = {"reuse_medio": rt.mean([r["reuse"] * 100 for r in later]) if later else None, "evaluados": sum(r["pec"] for r in rows), "totales_est": sum(r["total"] for r in rows),
                          "ttft_p50": rt.pctl([r["ttft"] for r in rows], 50), "ttft_p95": rt.pctl([r["ttft"] for r in rows], 95), "prompt_eval_s": sum(r["evalms"] for r in rows) / 1000,
                          "rupturas": len(brks), "primer_corte": (min(brks, key=lambda r: r["t"])["seg"], min(brks, key=lambda r: r["t"])["t"]) if brks else None,
                          "tokens_extra": sum(r["extra"] for r in brks), "turno1_tokens": rows[0]["pec"] if rows else 0,
                          "segmentos_rotos": sorted({r["seg"] for r in brks if r["seg"]}), "reps": reps}
            resumen[mlabel] = res
            base = res["base"]
            # reglas
            for v, d in res.items():
                if d["reuse_medio"] is not None and d["reuse_medio"] < 70:
                    segs = d["segmentos_rotos"]
                    capa = ("herramientas/sistema (estático) → congelar/normalizar" if any(s == "herramientas" or s.startswith("msg0") or s.startswith("msg1") for s in segs) else
                            f"el prefijo se rompe en {', '.join(segs)}" if segs else "no se detecta ruptura en el cliente → el servidor no reutiliza (¿modelo recargado, num_ctx cambiante, otra petición intercalada?)")
                    run.finding("alarma", f"{mlabel}/{v}: reutilización de caché {d['reuse_medio']:.0f} % (<70 %) → revisar capa: {capa}.")
            if base["rupturas"]:
                run.finding("aviso", f"{mlabel}: en `base` el prefijo se rompe {base['rupturas']} veces; primera en el turno {base['primer_corte'][1]} (segmento {base['primer_corte'][0]}), "
                                     f"coste ~{base['tokens_extra']:.0f} tokens extra evaluados → ver variante freeze_craft/normalize.")
            for v in ("normalize", "freeze_craft", "normalize+freeze"):
                if v in res and base["reuse_medio"] is not None and res[v]["reuse_medio"] is not None:
                    dr, dt = res[v]["reuse_medio"] - base["reuse_medio"], base["prompt_eval_s"] - res[v]["prompt_eval_s"]
                    saved = base["evaluados"] - res[v]["evaluados"]
                    if dr >= 5 or saved > 500:
                        run.finding("info", f"{mlabel}: {v} sube la reutilización {dr:+.1f} pts y ahorra {saved} tokens evaluados ({dt:+.1f} s de prefill) frente a base → candidato a activar por defecto.")
                    elif dr <= -5:
                        run.finding("aviso", f"{mlabel}: {v} EMPEORA la reutilización {dr:+.1f} pts → no activar.")
            if base["turno1_tokens"] > 0.5 * num_ctx:
                run.finding("alarma", f"{mlabel}: el prompt inicial (sistema+herramientas) ocupa {base['turno1_tokens']} tokens, >50 % de num_ctx={num_ctx} → reducir herramientas expuestas.")
        hdr = "| modelo | variante | reutilización media % | tokens evaluados | tokens totales est. | ahorro % | prefill s | TTFT p50 ms | TTFT p95 ms | rupturas | primer corte |\n|---|---|---|---|---|---|---|---|---|---|---|\n"
        L = []
        for model, res in resumen.items():
            for v, d in res.items():
                ah = 100 * (1 - d["evaluados"] / d["totales_est"]) if d["totales_est"] else 0
                L.append(f"| {model} | {v} | {rt._f(d['reuse_medio'], 1)} | {d['evaluados']} | {d['totales_est']:.0f} | {ah:.1f} | {d['prompt_eval_s']:.1f} | {d['ttft_p50']:.0f} | {d['ttft_p95']:.0f} | {d['rupturas']} | {d['primer_corte'] or '—'} |")
        run.section("A/B de variantes (turno 1 excluido de la reutilización)", hdr + "\n".join(L) +
                    "\n\nEsquemas expuestos (como los ofrece el agente; `--tools full` = las crudas, `--tools ambas` = A/B): " + "; ".join(f"{k}: {v['herramientas']} herramientas, {v['caracteres']} caracteres, num_ctx {v['num_ctx']}" for k, v in info_tools.items()) + ". «Tokens totales est.» = caracteres del prompt / (caracteres por token medidos en el turno 1 de cada variante); "
                    "La reutilización = max(por tokens, por tiempo): Ollama puede informar en `prompt_eval_count` el prompt completo aunque reutilice la caché; entonces cuenta el tiempo de prefill "
                    "relativo al turno 1 (`reutilizacion_tiempo`). Si ambas son ~0 % y el TTFT no baja, la caché de verdad no se reutiliza.")
        run.summary({"variantes": resumen, "herramientas": info_tools, "turnos": turns, "tools": args.tools})
    return rt.module_main(MODULE, go, argv, extra)


if __name__ == "__main__":
    sys.exit(main())
