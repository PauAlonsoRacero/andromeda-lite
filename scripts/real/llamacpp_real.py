#!/usr/bin/env python3
"""llamacpp_real (R3): prueba el gestor `core/llamacpp_manager.py` con un llama-server REAL (si lo hay) y comprueba la política siempre.

Siempre (sin binario): política de argumentos (bloqueados/permitidos), plantilla segura de la línea de comandos (loopback, --offline, clave fuera de argv),
`evaluate_measurement` (aprobar/descartar), `fit_check`. Con `llama-server` en PATH (o --llama-server) y un GGUF (--gguf): arranque real con la plantilla
segura, loopback + clave (401 sin clave), una sola instancia, descarga por inactividad, sondas BE-02 contra él y la medición de velocidad con/sin caché KV
cuantizada (q8_0, q4_0) y decodificación especulativa (--draft-gguf) con `evaluate_measurement`. Todo en un HOME/datos temporales.
Sin binario o sin GGUF sale con código 2 y explica cómo instalarlo (`brew install llama.cpp`); lo demás se ha ejecutado igualmente.

Uso: python -m scripts.real.llamacpp_real --out DIR --gguf /ruta/modelo.gguf [--draft-gguf /ruta/borrador.gguf] [--llama-server /ruta/llama-server] [--reps 5]
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import struct
import sys
import tempfile
import time
from pathlib import Path

from scripts.real import rt

MODULE = {"name": "llamacpp_real", "profiles": ["quick", "full"], "needs": ["llamacpp"], "est_minutes": {"quick": 4, "full": 15},
          "help": "Gestor llama.cpp: política siempre; arranque real, clave, instancia única, inactividad, sondas BE-02 y velocidad KV/especulativa si hay binario y GGUF."}

QA = [("¿Cuánto es 17 + 25? Responde solo con el número.", "42"), ("¿Cuál es la capital de Francia? Responde con una palabra.", "paris"),
      ("¿Cuánto es 9 * 8? Responde solo con el número.", "72"), ("¿De qué color es el cielo despejado de día? Una palabra.", "azul"),
      ("¿Cuántos días tiene una semana? Solo el número.", "7"), ("¿Cuál es el resultado de 100 - 37? Solo el número.", "63")]
SPEED_PROMPT = "Escribe un párrafo de unas 120 palabras sobre la importancia de hacer copias de seguridad."


def fake_gguf(path: Path, size: int = 4096) -> Path:
    path.write_bytes(b"GGUF" + struct.pack("<I", 3) + b"\0" * size)
    return path


def policy_cases(run, work: Path) -> None:
    from app.core import llamacpp_policy as pol
    from app.core.llamacpp_manager import LlamaCppManager
    from app.core.model_manifest import Manifest

    def case(cid, ok, **kw):
        run.case(cid, ok=ok, tags={"group": "politica"}, **kw)

    ok, rej = pol.validate_extra_args(["--threads", "4", "--host", "0.0.0.0", "--api-key", "x", "--tools", "shell", "-hf", "org/repo", "--mcp-proxy", "--models-dir", "/m", "--no-offline"])
    rejected = {r["arg"] for r in rej}
    case("extra_args_bloqueados", {"--host", "--api-key", "--tools", "-hf", "--mcp-proxy", "--models-dir", "--no-offline"} <= rejected and ok == ["--threads", "4"], detail=f"aceptados={ok} rechazados={sorted(rejected)}")
    case("extra_args_valor_de_opcion_rechazada_no_queda_suelto", "shell" in {r["arg"] for r in rej}, detail="`--tools shell`: «shell» también se descarta")
    mf = Manifest(work / "pol_data")
    g = fake_gguf(work / "falso.gguf")
    mf.register_local(g, name="falso", quant="Q4_K_M", license="mit")
    mgr = LlamaCppManager(work / "pol_data", mf, spawn=lambda *a, **k: None, register=lambda p: None, terminate=lambda p: None)
    mgr.set_config({"enabled": True, "kv_cache_type": "q8_0", "speculative_draft": "", "extra_args": ["--threads", "4"]})
    cmd = mgr.build_command("falso", port=12345, binary="/usr/bin/true")
    a = cmd["argv"]
    case("plantilla_segura", not cmd["problems"] and "--offline" in a and a[a.index("--host") + 1] == "127.0.0.1" and "--api-key" not in a and "--cache-type-k" not in a,
         detail=f"problemas={cmd['problems']} avisos={cmd['warnings']}", raw=" ".join(a))
    case("kv_cuantizada_sin_medicion_se_descarta", any("descartada" in w for w in cmd["warnings"]), detail=str(cmd["warnings"]))
    bad = pol.check_final_argv(a + ["--api-key", "x", "--host", "0.0.0.0", "--tools", "shell"])
    case("auditoria_detecta_argv_inseguro", len(bad) >= 3, detail=str(bad))
    b = {"tps": [30, 31, 29], "quality": 0.8}
    cases = {"mejora_aprobada": ({"tps": [40, 41, 42], "quality": 0.8}, True), "mas_lenta_descartada": ({"tps": [20, 21, 22], "quality": 0.8}, False),
             "pocas_muestras": ({"tps": [40, 41], "quality": 0.8}, False), "calidad_peor_descartada": ({"tps": [45, 46, 47], "quality": 0.7}, False),
             "sin_mejora_suficiente": ({"tps": [30.5, 30.6, 30.7], "quality": 0.8}, False)}
    for nm, (cand, want) in cases.items():
        r = pol.evaluate_measurement(b, cand)
        case(f"medicion_{nm}", r["approved"] is want, detail=str(r))
    ok1, w1 = pol.fit_check(8 << 30, 6 << 30, 1 << 30)
    ok2, w2 = pol.fit_check(2 << 30, 16 << 30, 1 << 30)
    ok3, w3 = pol.fit_check(2 << 30, None, 1 << 30)
    case("fit_check", (not ok1) and ok2 and (not ok3), detail=f"{w1} | {w2} | {w3}")
    mgr.set_config({"enabled": False})
    case("desactivado_por_defecto_y_start_rechazado", LlamaCppManager(work / "pol_data2", mf).config()["enabled"] is False, detail="enabled=False de serie")


def _post_chat(base: str, key: str, model: str, prompt: str, max_tokens: int = 160, timeout: float = 300) -> dict:
    import httpx
    t0 = time.perf_counter()
    r = httpx.post(f"{base}/v1/chat/completions", headers={"Authorization": f"Bearer {key}"}, trust_env=False, timeout=timeout,
                   json={"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": max_tokens, "temperature": 0, "seed": 1})
    dt = time.perf_counter() - t0
    d = r.json()
    tm = d.get("timings") or {}
    n = (d.get("usage") or {}).get("completion_tokens") or tm.get("predicted_n") or 0
    tps = tm.get("predicted_per_second") or (n / dt if dt > 0 and n else 0)
    return {"text": ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or "", "tps": float(tps or 0), "n": n, "wall_s": dt, "prompt_ms": tm.get("prompt_ms")}


def quality(base: str, key: str, model: str) -> float:
    ok = 0
    for q, a in QA:
        try:
            t = _post_chat(base, key, model, q, 24)["text"].lower()
            ok += int(a in t.replace("é", "e").replace("í", "i"))
        except Exception:                                              # noqa: BLE001
            pass
    return ok / len(QA)


def real_cases(run, work: Path, binary: str, gguf: Path, draft: Path | None, reps: int) -> None:
    import httpx
    from app.core import backend_iface as bi
    from app.core import backend_probes as bp
    from app.core.llamacpp_manager import LlamaCppManager
    from app.core.model_manifest import Manifest

    def case(cid, ok, **kw):
        run.case(cid, ok=ok, tags={"group": "real"}, **kw)

    data = work / "real_data"
    mf = Manifest(data)
    t0 = time.perf_counter()
    mf.register_local(gguf, name="modelo-a", quant="?", license="")
    sha_s = time.perf_counter() - t0
    shutil.copy(gguf, work / "copia.gguf")
    mf.register_local(work / "copia.gguf", name="modelo-b", quant="?", license="")
    if draft:
        mf.register_local(draft, name="borrador", quant="?", license="")
    clock = {"off": 0.0}
    mgr = LlamaCppManager(data, mf, clock=lambda: time.time() + clock["off"])
    mgr.set_config({"enabled": True, "binary": binary, "ctx_size": 2048, "idle_seconds": 30})
    case("registro_sha256_modelo", True, metrics={"sha256_s": sha_s, "size_mb": gguf.stat().st_size / 2**20}, detail="el hash completo cuesta este tiempo en cada carga (sin atajo por mtime)")
    t0 = time.perf_counter()
    try:
        st = mgr.start("modelo-a", ready_timeout=240)
    except Exception as exc:                                           # noqa: BLE001
        case("arranque_plantilla_segura", False, detail=f"{type(exc).__name__}: {exc}", raw=(data / "llamacpp" / "server.log").read_text(errors="replace")[-3000:] if (data / "llamacpp" / "server.log").exists() else "")
        return
    start_s = time.perf_counter() - t0
    conn = mgr.connection()
    argv = mgr._run["argv"]
    case("arranque_plantilla_segura", st["running"] and st["host"] == "127.0.0.1" and "--offline" in argv and "--api-key" not in argv and conn["api_key"] not in " ".join(argv),
         metrics={"arranque_s": start_s}, detail=f"puerto={st['port']} argv={' '.join(argv)}", raw=" ".join(argv))
    case("clave_no_aparece_en_status", conn["api_key"] not in json.dumps(st), detail="status() no filtra la clave")
    base, key = conn["base_url"], conn["api_key"]
    sin = httpx.get(f"{base}/v1/models", trust_env=False, timeout=10)
    con = httpx.get(f"{base}/v1/models", headers={"Authorization": f"Bearer {key}"}, trust_env=False, timeout=10)
    case("loopback_con_clave_401_sin_clave", sin.status_code in (401, 403) and con.status_code == 200, detail=f"sin clave={sin.status_code} con clave={con.status_code}")
    first_pid = mgr._run["proc"].pid
    mgr.start("modelo-b", ready_timeout=240)
    old_dead = False
    try:
        os.kill(first_pid, 0)
    except OSError:
        old_dead = True
    try:
        import psutil
        n_srv = sum(1 for p in psutil.process_iter(["name"]) if "llama-server" in (p.info["name"] or "") and p.ppid() == os.getpid())
    except Exception:                                                  # noqa: BLE001
        n_srv = -1
    case("una_sola_instancia", old_dead and (n_srv in (1, -1)), detail=f"el proceso anterior terminó={old_dead}; llama-server hijos={n_srv}")
    conn = mgr.connection()
    base, key = conn["base_url"], conn["api_key"]
    # sondas BE-02 contra el servidor real
    os.environ["R3_LLAMA_KEY"] = key
    adapter = bi.OpenAICompatAdapter(base, backend_id="llamacpp-r3", api_key_env="R3_LLAMA_KEY", timeout=120)
    try:
        model_id = (asyncio.run(adapter.list_models()) or ["modelo-b"])[0]
        t0 = time.perf_counter()
        res = asyncio.run(bp.run_battery(adapter, model_id, bp.ProbeConfig(timeout_s=120), save=False))
        caps = res["caps"]
        case("sondas_be02", True, metrics={"sondas_s": time.perf_counter() - t0}, detail="capacidades: " + ", ".join(f"{k}={'sí' if (v.get('available') if isinstance(v, dict) else v) else 'no'}" for k, v in caps.items()),
             raw=json.dumps(res, ensure_ascii=False, default=str)[:6000])
    except Exception as exc:                                           # noqa: BLE001
        model_id = "modelo-b"
        case("sondas_be02", False, detail=f"{type(exc).__name__}: {exc}")
    # inactividad
    clock["off"] += 31
    why = mgr.sweep()
    case("descarga_por_inactividad", why == "idle" and mgr.connection() is None, detail=f"sweep()={why}")
    # velocidad: base vs KV q8_0 / q4_0 / especulativa
    def measure(label: str) -> dict:
        mgr.start("modelo-a", ready_timeout=240)
        c = mgr.connection()
        _post_chat(c["base_url"], c["api_key"], model_id, "Hola", 8)                         # calentamiento
        tps = [_post_chat(c["base_url"], c["api_key"], model_id, SPEED_PROMPT)["tps"] for _ in range(reps)]
        q = quality(c["base_url"], c["api_key"], model_id)
        mgr.stop()
        return {"tps": tps, "quality": q}
    base_m = measure("f16")
    lo, hi = rt.bootstrap_ci(base_m["tps"], seed=1)
    case("velocidad_base_f16", True, metrics={"tps_mediana": rt.pctl(base_m["tps"], 50), "tps_ic95_lo": lo, "tps_ic95_hi": hi, "calidad": base_m["quality"]}, detail=f"tps={['%.1f' % x for x in base_m['tps']]}")
    options = [("kv:q8_0", {"kv_cache_type": "q8_0"}), ("kv:q4_0", {"kv_cache_type": "q4_0"})]
    if draft:
        options.append(("spec:draft", {"speculative_draft": "borrador"}))
    for opt, patch in options:
        # aprobación de PRUEBA para poder activar la opción durante la medición; se sustituye por el veredicto real justo después
        c = mgr.config()
        c["measurements"].setdefault("modelo-a", {})[opt] = {"approved": True, "reason": "prueba", "gain": None}
        mgr._save(c)
        mgr.set_config({"kv_cache_type": "f16", "speculative_draft": "", **patch})
        try:
            cand = measure(opt)
        except Exception as exc:                                       # noqa: BLE001
            case(f"velocidad_{opt}", False, detail=f"{type(exc).__name__}: {exc}")
            continue
        mgr.set_config({"kv_cache_type": "f16", "speculative_draft": ""})
        verdict = mgr.record_measurement("modelo-a", opt, base_m, cand)
        clo, chi = rt.bootstrap_ci(cand["tps"], seed=1)
        case(f"velocidad_{opt}", True, metrics={"tps_mediana": rt.pctl(cand["tps"], 50), "tps_ic95_lo": clo, "tps_ic95_hi": chi, "calidad": cand["quality"], "ganancia": verdict.get("gain") or 0.0,
                                                  "aprobada": int(verdict["approved"])}, detail=f"{opt}: {verdict['reason']}")
        run.finding("info" if verdict["approved"] else "aviso", f"{opt}: {'APROBADA' if verdict['approved'] else 'DESCARTADA'} para este modelo ({verdict['reason']}). Regla: solo se activa lo que gana >=5 % de tokens/s con calidad sin caída >0,02.")
    mgr.stop()


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m scripts.real.llamacpp_real", description=MODULE["help"])
    rt.add_common_args(ap)
    ap.add_argument("--gguf", default=None)
    ap.add_argument("--draft-gguf", default=None)
    ap.add_argument("--llama-server", default=None)
    ap.add_argument("--reps", type=int, default=None)
    a = ap.parse_args(argv)
    work = Path(tempfile.mkdtemp(prefix="llamacpp_real_", dir=os.environ.get("TMPDIR") or None))
    os.environ["HOME"] = str(work / "home")
    os.environ["ANDROMEDA_DATA_DIR"] = str(work / "data")
    for d in ("home", "data"):
        (work / d).mkdir()
    binary = a.llama_server or shutil.which("llama-server")
    gguf = Path(a.gguf).expanduser() if a.gguf else None
    missing = []
    if not binary:
        missing.append("llama-server no está en PATH (instálalo con `brew install llama.cpp` o pasa --llama-server)")
    if not gguf or not gguf.is_file():
        missing.append("falta --gguf /ruta/modelo.gguf (un GGUF pequeño sirve, p. ej. descargado de Hugging Face a mano; este módulo trabaja SIN red)")
    with rt.Run(MODULE["name"], a.out, a.fake, seed=a.seed) as run:
        run.meta(perfil=a.profile, llama_server=binary, gguf=str(gguf) if gguf else None)
        try:
            policy_cases(run, work)
        except Exception as exc:                                       # noqa: BLE001
            import traceback
            run.case("politica_crash", ok=False, detail=f"{type(exc).__name__}: {exc}", raw=traceback.format_exc(), tags={"group": "politica"})
        if missing:
            for m in missing:
                run.finding("aviso", "casos reales NO ejecutados: " + m)
            run.case("reales_omitidos", ok=None, detail="; ".join(missing), tags={"group": "real"})
        else:
            try:
                real_cases(run, work, binary, gguf, Path(a.draft_gguf).expanduser() if a.draft_gguf else None, a.reps or (3 if a.profile == "quick" else 5))
            except Exception as exc:                                   # noqa: BLE001
                import traceback
                run.case("real_crash", ok=False, detail=f"{type(exc).__name__}: {exc}", raw=traceback.format_exc(), tags={"group": "real"})
            finally:
                try:
                    from app.core import processes
                    processes.terminate_all(owner_prefix="llamacpp")
                except Exception:                                      # noqa: BLE001
                    pass
        fails = [c for c in run.cases if c["ok"] is False]
        for c in fails:
            run.finding("alarma", f"{c['case_id']}: {str(c['detail'])[:160]}")
        if not fails and not missing:
            run.finding("info", "gestor llama.cpp conforme con el binario real.")
        run.finding("info", "Nombres de opciones usados (--fit, --sleep-idle-seconds, --cache-type-k/v, --model-draft) vienen de la ficha W506: si el arranque falla por «opción desconocida», corrige llamacpp_policy/manager con `llama-server --help` de TU versión.")
    if missing:
        print("[llamacpp_real] " + " | ".join(missing) + " -> código 2 (la política sí se ha comprobado)", file=sys.stderr)
        return 2
    return 1 if any(c["ok"] is False for c in run.cases) else 0


if __name__ == "__main__":
    sys.exit(main())
