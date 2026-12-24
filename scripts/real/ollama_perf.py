"""ollama_perf (R1): rendimiento real por modelo y tamaño de prompt (TTFT, tokens/s de prompt y de generación), frío vs caliente, memoria,
degradación con contexto lleno, concurrencia 1/2/4 y comparación del num_ctx de Andromeda con el real."""
from __future__ import annotations

import sys
import time
from concurrent.futures import ThreadPoolExecutor

from scripts.real import rt

MODULE = {"name": "ollama_perf", "profiles": ["quick", "full"], "needs": ["ollama"], "est_minutes": {"quick": 6, "full": 45},
          "help": "TTFT y tokens/s por tamaño de prompt (128..contexto real), frío vs caliente, memoria (ollama ps), degradación, concurrencia 1/2/4, num_ctx de Andromeda vs real."}

VOC = ("casa río luz mesa tiempo cambio idea rojo ciudad libro mano agua fuego camino noche verde sistema dato regla piedra nube puente torre "
       "mapa viento hoja cable pantalla ruido cuerda barco campo valle motor señal archivo carpeta correo texto lista nota clave voz imagen "
       "plano muro techo suelo lluvia sol luna monte playa isla tren coche calle plaza parque jardín sala cocina").split()
TAIL = "\n\nAhora cuenta del 1 al 60 separados por comas, sin escribir nada más."


def filler(n_words: int, nonce: int) -> str:
    """Texto sin repeticiones exactas entre peticiones (el nonce al inicio impide reutilizar la caché de prefijo)."""
    import random
    r = random.Random(nonce)
    return f"[ref {nonce:08x}] " + " ".join(r.choice(VOC) for _ in range(max(1, n_words)))


def build(tokens_target: int, ratio: float, nonce: int) -> list[dict]:
    return [{"role": "user", "content": filler(int(max(1, tokens_target - 40) / ratio), nonce) + TAIL}]


def calibrate(env, model, num_ctx) -> float:
    """tokens por palabra del modelo con el texto de relleno."""
    r = env.client.chat(model, [{"role": "user", "content": filler(300, 12345)}], options={"num_predict": 1, "num_ctx": num_ctx, "temperature": 0})
    t = r.get("prompt_eval_count") or 0
    return max(0.5, min(4.0, t / 300)) if t else 1.4


def one(env, model, msgs, num_ctx, args, n_pred=64):
    r = env.client.chat(model, msgs, stream=True, options={"num_ctx": num_ctx, "num_predict": n_pred, "temperature": 0, "seed": args.seed})
    return r


def met(r):
    return {k: r[k] for k in ("ttft_ms", "prompt_tps", "gen_tps", "load_ms", "wall_ms", "prompt_eval_count", "eval_count") if r.get(k) is not None}


def mem_of(env, model):
    for p in env.client.ps():
        if p.get("name") == model or p.get("model") == model:
            sz, vr = p.get("size") or 0, p.get("size_vram") or 0
            return {"size_gb": round(sz / 2**30, 2), "vram_gb": round(vr / 2**30, 2), "offload_pct": round(100 * (1 - vr / sz), 1) if sz else None,
                    "context_length": p.get("context_length")}
    return None


def main(argv=None) -> int:
    def go(run, env, args, models):
        from app.context.numctx import choose_num_ctx
        n = args.n or 5
        quick = args.profile == "quick"
        ram = rt.ram_gb() or 8.0
        rows = []
        for model in models:
            sh = {}
            try:
                sh = env.client.show(model)
            except rt.OllamaError:
                pass
            dctx = next((int(v) for k, v in (sh.get("model_info") or {}).items() if str(k).endswith(".context_length") and isinstance(v, (int, float))), None) or 8192
            and_ctx = choose_num_ctx(model, ram, dctx).num_ctx
            sizes = [128, 512, 2048] if quick else [128, 512, 2048, 4096, 8192, 16384, 32768]
            max_real = min(dctx, 32768 if not quick else 8192)
            sizes = [s for s in sizes if s + 768 <= max_real] or [128]
            if not quick and dctx - 768 > sizes[-1] and dctx <= 65536 and ram >= 24:
                sizes.append(dctx - 768)                # hasta el contexto real declarado (solo con RAM suficiente)
            sweep_ctx = min(dctx, max(sizes) + 768)
            tag = {"model": model}
            # 0) arranque: descarga, mide carga en frío y en caliente
            cold_n = 3 if quick else 5
            cold, warm = [], []
            for i in range(cold_n):
                env.client.unload(model)
                time.sleep(0.5 if args.fake else 2.0)
                r = one(env, model, [{"role": "user", "content": f"[{i}] Di OK."}], sweep_ctx, args, 4)
                w = one(env, model, [{"role": "user", "content": f"[w{i}] Di OK."}], sweep_ctx, args, 4)
                cold.append(r["wall_ms"] if not r["error"] else None)
                warm.append(w["wall_ms"] if not w["error"] else None)
                run.case(f"{model}.arranque.{i}", ok=not r["error"] and not w["error"], metrics={"frio_total_ms": r["wall_ms"], "frio_load_ms": r["load_ms"] or 0, "caliente_total_ms": w["wall_ms"],
                                                                                                "caliente_load_ms": w["load_ms"] or 0}, detail=r["error"] or w["error"],
                         raw={"frio": r["content"], "caliente": w["content"]}, tags={"group": "frio_vs_caliente", **tag})
            mem0 = mem_of(env, model)
            ratio = calibrate(env, model, sweep_ctx)
            # 1) barrido por tamaño de prompt
            by_size: dict[int, dict] = {}
            for size in sizes:
                reps = n if size <= 2048 or not quick else min(n, 3)
                tt, pt, gt = [], [], []
                for i in range(reps):
                    msgs = build(size, ratio, args.seed * 100003 + size * 131 + i)
                    r = one(env, model, msgs, sweep_ctx, args)
                    ok = not r["error"] and bool(r["content"].strip() or r["tool_calls"])
                    real_in = r["prompt_eval_count"] or 0
                    run.case(f"{model}.prompt{size}.{i}", ok=ok, metrics={**met(r), "objetivo_tokens": size}, detail=r["error"] or (f"el servidor evaluó {real_in} tokens de {size} pedidos (¿recorte?)" if real_in and real_in < size * 0.8 else None),
                             raw={"content": r["content"], "error": r["error"], "final": r["final"]}, tags={"group": f"prompt_{size}", **tag})
                    if ok:
                        tt.append(r["ttft_ms"] or r["wall_ms"]); pt.append(r["prompt_tps"] or 0); gt.append(r["gen_tps"] or 0)
                by_size[size] = {"ttft": rt.summ(tt)["media"], "prompt_tps": rt.summ(pt)["media"], "gen_tps": rt.summ(gt)["media"]}
            mem1 = mem_of(env, model)
            # 2) num_ctx de Andromeda frente al real: ¿se respeta y cuánto ocupa?
            if and_ctx != sweep_ctx:
                env.client.unload(model)
                time.sleep(0.5 if args.fake else 2.0)
            tgt = int(min(and_ctx, dctx) * 0.8)
            r = one(env, model, build(tgt, ratio, 777), min(and_ctx, dctx), args)
            mem2 = mem_of(env, model)
            seen = r["prompt_eval_count"] or 0
            trunc = bool(seen) and seen < tgt * 0.85
            run.case(f"{model}.numctx_andromeda", ok=not r["error"] and not trunc, metrics={"num_ctx_andromeda": and_ctx, "num_ctx_declarado": dctx, "prompt_pedido": tgt, "prompt_visto": seen, **met(r)},
                     detail=r["error"] or f"Andromeda usa num_ctx={and_ctx} (modelo declara {dctx}); con prompt de {tgt} el servidor evaluó {seen}" + ("; ps.context_length=" + str(mem2.get("context_length")) if mem2 else ""),
                     raw={"mem": mem2, "final": r["final"]}, tags={"group": "numctx", **tag})
            if mem2 and mem2.get("context_length") and mem2["context_length"] != and_ctx:
                run.finding("aviso", f"{model}: Andromeda pide num_ctx={and_ctx} pero `ollama ps` reporta {mem2['context_length']} → Ollama no respeta (o recarga) la ventana pedida.")
            if trunc:
                run.finding("alarma", f"{model}: con num_ctx={and_ctx} un prompt de {tgt} tokens se evalúa solo hasta {seen} → recorte silencioso; revisar `choose_num_ctx` / presupuesto.")
            if mem2:
                run.case(f"{model}.memoria", ok=None, metrics={"mem_gb": mem2["size_gb"], "vram_gb": mem2["vram_gb"], "offload_cpu_pct": mem2["offload_pct"] or 0}, detail=str(mem2), raw={"tras_arranque": mem0, "tras_barrido": mem1, "a_num_ctx_andromeda": mem2},
                         tags={"group": "memoria", **tag})
                if (mem2["offload_pct"] or 0) > 10:
                    run.finding("alarma", f"{model}: {mem2['offload_pct']} % del modelo en CPU (no cabe en GPU/memoria unificada con num_ctx={and_ctx}) → bajar num_ctx, cuantización menor o modelo más pequeño.")
            # 3) concurrencia
            conc = {}
            for k in (1, 2, 4):
                for rep in range(2 if quick else 3):
                    t0 = time.perf_counter()
                    msgs = lambda j: [{"role": "user", "content": f"[c{k}{rep}{j}] {filler(60, k * 1000 + rep * 10 + j)}{TAIL}"}]
                    with ThreadPoolExecutor(max_workers=k) as ex:
                        rs = list(ex.map(lambda j: one(env, model, msgs(j), sweep_ctx, args, 48), range(k)))
                    wall = time.perf_counter() - t0
                    toks = sum(x["eval_count"] or 0 for x in rs)
                    errs = sum(1 for x in rs if x["error"])
                    lat = [x["wall_ms"] for x in rs]
                    conc.setdefault(k, []).append(toks / wall if wall else 0)
                    run.case(f"{model}.concurrencia{k}.{rep}", ok=errs == 0, metrics={"tokens_s_agregado": toks / wall if wall else 0, "lat_p50_ms": rt.pctl(lat, 50), "lat_max_ms": max(lat), "errores": errs},
                             detail=f"{errs} errores" if errs else None, raw=[{"content": x["content"], "error": x["error"]} for x in rs], tags={"group": f"concurrencia_{k}", **tag})
            c1, c4 = rt.mean(conc[1]), rt.mean(conc[4])
            if c1 and c4 / c1 < 1.3:
                run.finding("aviso", f"{model}: con 4 peticiones el rendimiento agregado es {c4 / c1:.2f}× el de 1 → Ollama las serializa; subagentes/paralelo no ganan tiempo (OLLAMA_NUM_PARALLEL).")
            # reglas
            first, last = by_size[sizes[0]], by_size[sizes[-1]]
            g0 = by_size[512]["gen_tps"] if 512 in by_size else first["gen_tps"]
            if g0 and g0 < 8:
                run.finding("alarma", f"{model}: generación {g0:.1f} tok/s (<8) → inutilizable para agente; modelo más pequeño o más cuantizado.")
            if first["gen_tps"] and last["gen_tps"] and last["gen_tps"] < 0.6 * first["gen_tps"]:
                run.finding("aviso", f"{model}: la generación cae de {first['gen_tps']:.1f} a {last['gen_tps']:.1f} tok/s con {sizes[-1]} tokens de prompt (-{100 * (1 - last['gen_tps'] / first['gen_tps']):.0f} %) → limitar contexto efectivo.")
            t4k = by_size.get(4096) or by_size.get(2048)
            if t4k and t4k["ttft"] and t4k["ttft"] > 10000:
                run.finding("alarma", f"{model}: TTFT {t4k['ttft'] / 1000:.1f} s con ~4k tokens → la primera respuesta se siente colgada; reducir capas/herramientas del prompt o aprovechar la caché de prefijo.")
            cl = [x for x in cold if x]
            if cl and rt.mean(cl) > 30000:
                run.finding("aviso", f"{model}: carga en frío {rt.mean(cl) / 1000:.0f} s → mantener keep_alive largo y precargar al abrir la app.")
            rows.append({"modelo": model, "num_ctx_andromeda": and_ctx, "ctx_declarado": dctx, "frio_ms": rt.mean(cl) if cl else None, "caliente_ms": rt.mean([x for x in warm if x]) if any(warm) else None,
                         "por_tamano": by_size, "concurrencia_tok_s": {k: rt.mean(v) for k, v in conc.items()}, "memoria": mem2})
        hdr = "| modelo | tamaño prompt | TTFT ms | prompt tok/s | gen tok/s |\n|---|---|---|---|---|\n"
        body = "\n".join(f"| {r['modelo']} | {s} | {rt._f(v['ttft'], 0)} | {rt._f(v['prompt_tps'], 0)} | {rt._f(v['gen_tps'], 1)} |" for r in rows for s, v in r["por_tamano"].items())
        run.section("Tabla por tamaño de prompt (medias)", hdr + body)
        run.summary({"rendimiento": rows})
    return rt.module_main(MODULE, go, argv)


if __name__ == "__main__":
    sys.exit(main())
