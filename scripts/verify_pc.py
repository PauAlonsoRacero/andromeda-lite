"""Verificación en la máquina real (Ollama + SO). Un solo comando, deja un informe en eval/results/verify-pc.md.

    python scripts/verify_pc.py                      # todo lo que se pueda con lo instalado
    python scripts/verify_pc.py --quick              # sólo comprobaciones rápidas (sin evals largos)
    python scripts/verify_pc.py --model qwen3:8b --small-model qwen3:4b --embed nomic-embed-text

Qué hace (y qué NO inventa):
  1. Entorno: Ollama (versión, modelos, GPU), Python, keyring.
  2. Keyring real del sistema: roundtrip + migración desde fichero + protection().
  3. Evals con modelo REAL: memoria (embeddings), herramientas, contexto, fiabilidad de herramientas.
  4. Prompt cache / recarga por num_ctx: tiempos medidos tal cual (sin interpretar de más).
  5. Arranque de `ollama serve` con launch_env (como desktop.py).
Cada paso registra OK / FALLO / OMITIDO con el motivo. Nada se simula.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
OUT = ROOT / "eval" / "results"
OUT.mkdir(parents=True, exist_ok=True)
URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
LOG: list[str] = []


def say(line: str = "") -> None:
    print(line, flush=True)
    LOG.append(line)


def section(t: str) -> None:
    say(f"\n## {t}")


def http(path: str, body: dict | None = None, timeout: float = 120):
    req = urllib.request.Request(URL + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode() or "{}")


def run(cmd: list[str], timeout: int = 3600) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout + p.stderr).strip()
    except Exception as exc:                                  # noqa: BLE001
        return 99, f"{type(exc).__name__}: {exc}"


def tail(txt: str, n: int = 12) -> str:
    return "\n".join(txt.splitlines()[-n:])


_SERVER: subprocess.Popen | None = None


def _alive() -> bool:
    try:
        http("/api/tags", timeout=3)
        return True
    except Exception:                                         # noqa: BLE001
        return False


def _autostart() -> None:
    """Si Ollama no corre, lo arranca con el mismo entorno que usa desktop.py y lo para al terminar."""
    global _SERVER
    if shutil.which("ollama") is None:
        return
    from app.core.inference_tuning import launch_env
    env = launch_env(dict(os.environ), has_nvidia=shutil.which("nvidia-smi") is not None)
    say("- Ollama no respondía: arrancando `ollama serve` con launch_env (se parará al terminar)")
    _SERVER = subprocess.Popen(["ollama", "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        time.sleep(0.5)
        if _alive():
            return


def step_env(a) -> list[str]:
    section("1. Entorno")
    say(f"- SO: {platform.platform()} · Python {platform.python_version()}")
    rc, out = run(["ollama", "--version"], 20)
    say(f"- ollama --version: {out.splitlines()[-1] if rc == 0 and out else 'NO ENCONTRADO en PATH (rc=%d)' % rc}")
    rc, out = run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], 20)
    say(f"- GPU NVIDIA: {out if rc == 0 else 'no detectada (nvidia-smi no responde)'}")
    names: list[str] = []
    if not _alive():
        _autostart()
    try:
        tags = http("/api/tags", timeout=5)
        names = [m["name"] for m in tags.get("models", [])]
        say(f"- API Ollama en {URL}: responde · {len(names)} modelos: {', '.join(names)}")
    except Exception as exc:                                  # noqa: BLE001
        say(f"- API Ollama en {URL}: NO responde ({type(exc).__name__}). Abre la app de Ollama o `ollama serve`.")
    try:
        import keyring  # noqa: F401
        say("- keyring: instalado")
    except ImportError:
        say("- keyring: NO instalado (pip install keyring) → el paso 2 se omite")
    return names


def pick(names: list[str], want: str) -> str | None:
    for n in names:
        if n == want or n.split(":")[0] == want.split(":")[0] and (":" not in want or n == want):
            return n
    return None


def step_pytest() -> None:
    section("2. Tests en esta máquina (Windows)")
    rc, out = run([sys.executable, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider", "-rf"], 3600)
    fails = [ln for ln in out.splitlines() if ln.startswith("FAILED")]
    say(f"- pytest rc={rc}\n```\n{tail(out, 4)}\n```")
    for f in fails[:30]:
        say(f"  - {f[:200]}")
    # diagnóstico del lector aislado de documentos (subproceso)
    code = ("import sys;sys.path.insert(0,'backend');import zipfile,tempfile,os;from app.core import doc_reader as d;"
            "p=os.path.join(tempfile.mkdtemp(),'a.txt');open(p,'w').write('hola');print(d.read_document_isolated(p)['pages'][0]['text'][:20])")
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    say(f"- lector aislado (txt): rc={p.returncode} {(p.stdout or p.stderr).strip()[-300:]}")


def step_keyring() -> None:
    section("3. Keyring del sistema (F46)")
    env = dict(os.environ)
    env.pop("ANDROMEDA_SECRETS_BACKEND", None)
    code = (
        "import json,sys;sys.path.insert(0,'backend');"
        "import tempfile;from app.mcp import secrets_store as s;"
        "d=tempfile.mkdtemp();s.init(d);print(json.dumps(s.protection(),ensure_ascii=False))"
    )
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, env=env, encoding="utf-8", errors="replace")
    say(f"- protection(): {(p.stdout or p.stderr).strip()[-400:]}")
    try:
        import keyring
        say(f"- backend keyring: {type(keyring.get_keyring()).__module__}.{type(keyring.get_keyring()).__name__}")
        keyring.set_password("andromeda-verify", "probe", "x1")
        ok = keyring.get_password("andromeda-verify", "probe") == "x1"
        keyring.delete_password("andromeda-verify", "probe")
        say(f"- roundtrip set/get/delete: {'OK' if ok else 'FALLO'}")
    except Exception as exc:                                  # noqa: BLE001
        say(f"- roundtrip: FALLO ({type(exc).__name__}: {exc})")


def step_evals(a, names: list[str]) -> None:
    section("4. Evals con modelo real")
    py = sys.executable
    emb = pick(names, a.embed)
    if emb:
        for tag_model in [emb] + [m for m in (pick(names, "qwen3-embedding"), pick(names, "bge-m3"), pick(names, "embeddinggemma")) if m]:
            rc, out = run([py, "eval/memory/run.py", "--mode", "ollama", "--embed-model", tag_model, "--tag", "pc-" + tag_model.replace(":", "_").replace("/", "_")], 1800)
            say(f"- memoria · embeddings `{tag_model}` (rc={rc}):\n```\n{tail(out, 8)}\n```")
    else:
        say(f"- memoria: OMITIDO (no hay `{a.embed}`; `ollama pull {a.embed}`)")
    for m in dict.fromkeys([a.model, a.small_model]):
        real = pick(names, m)
        if not real:
            say(f"- herramientas/contexto con `{m}`: OMITIDO (no instalado)")
            continue
        for ev in ("tools", "context"):
            t0 = time.time()
            rc, out = run([py, f"eval/{ev}/run.py", "--mode", "ollama", "--model", real, "--tag", f"pc-{real.replace(':', '_')}"], 3600)
            say(f"- {ev} · `{real}` (rc={rc}, {time.time() - t0:.0f}s):\n```\n{tail(out, 14)}\n```")


def step_reliability(a, names: list[str]) -> None:
    section("5. Fiabilidad de herramientas (12 sondas, native vs structured)")
    from app.agent.capabilities import model_capabilities
    from app.agent.ollama_chat import make_chat
    from app.agent.reliability import assess
    for m in dict.fromkeys([a.model, a.small_model]):
        real = pick(names, m)
        if not real:
            say(f"- `{m}`: OMITIDO (no instalado)")
            continue
        try:
            async def go():
                caps = await model_capabilities(URL, real)
                chat = make_chat(URL, real, options={"temperature": 0, "num_ctx": 4096}, timeout=180.0)
                return caps, await assess(chat, real, declared_tools=caps.tools)
            caps, prof = asyncio.run(go())
            say(f"- `{real}` declara tools={caps.tools}: native={prof.native_rating} {prof.native and prof.native.get('rate')} · "
                f"structured={prof.structured_rating} {prof.structured.get('rate')} → modo `{prof.recommended_mode}` ({prof.tools_rating}). {prof.reason}")
        except Exception as exc:                              # noqa: BLE001
            say(f"- `{real}`: FALLO ({type(exc).__name__}: {exc})")


def step_numctx(a, names: list[str]) -> None:
    section("6. Recarga por num_ctx y prompt cache (tiempos medidos)")
    real = pick(names, a.small_model) or pick(names, a.model)
    if not real:
        say("- OMITIDO (sin modelo)")
        return
    prompt = "Resume en una frase: " + ("La memoria semántica guarda hechos del usuario con fecha. " * 60)

    def call(ctx: int, keep: str = "5m") -> float:
        t0 = time.time()
        http("/api/generate", {"model": real, "prompt": prompt, "stream": False, "keep_alive": keep,
                               "options": {"num_ctx": ctx, "num_predict": 8, "temperature": 0}}, timeout=600)
        return time.time() - t0
    try:
        seq = [("carga fría num_ctx=4096", 4096), ("misma ctx (caliente)", 4096), ("mismo prompt otra vez (cache)", 4096),
               ("cambio a num_ctx=8192 (¿recarga?)", 8192), ("vuelta a 4096", 4096)]
        for label, ctx in seq:
            say(f"- {label}: {call(ctx):.2f}s")
        say("- Lectura: si «cambio a 8192» es claramente más lento que «caliente», cambiar num_ctx recarga el modelo.")
    except Exception as exc:                                  # noqa: BLE001
        say(f"- FALLO ({type(exc).__name__}: {exc})")


def step_matryoshka(a, names: list[str]) -> None:
    section("7. Embeddings: dimensiones y truncado Matryoshka")
    emb = pick(names, a.embed)
    if not emb:
        say("- OMITIDO (sin modelo de embeddings)")
        return
    try:
        r = http("/api/embed", {"model": emb, "input": ["hola mundo", "hello world", "receta de paella"]})
        vs = r["embeddings"]
        import math

        def cos(x, y):
            return sum(p * q for p, q in zip(x, y, strict=False)) / (math.sqrt(sum(p * p for p in x)) * math.sqrt(sum(q * q for q in y)))
        d = len(vs[0])
        say(f"- `{emb}`: dim={d}; cos(hola,hello)={cos(vs[0], vs[1]):.3f}; cos(hola,paella)={cos(vs[0], vs[2]):.3f}")
        h = d // 2
        say(f"- truncado a {h}: cos(hola,hello)={cos(vs[0][:h], vs[1][:h]):.3f}; cos(hola,paella)={cos(vs[0][:h], vs[2][:h]):.3f} "
            "(sólo es válido si el modelo está entrenado con Matryoshka; nomic-embed-text v1.5 lo está, v1 no está garantizado)")
    except Exception as exc:                                  # noqa: BLE001
        say(f"- FALLO ({type(exc).__name__}: {exc})")


def step_launch() -> None:
    section("8. desktop.py: arranque de `ollama serve` con launch_env")
    if shutil.which("ollama") is None:
        say("- OMITIDO (ollama no está en PATH)")
        return
    if _SERVER is not None:
        say(f"- `ollama serve` arrancado por el script con launch_env: {'respondió' if _alive() else 'NO respondió'}")
        return
    if _alive():
        say("- Ollama ya estaba en marcha (app); para probar el arranque cierra Ollama (bandeja → Quit) y repite.")
        return
    from app.core.inference_tuning import launch_env
    has_nvidia = shutil.which("nvidia-smi") is not None
    env = launch_env(dict(os.environ), has_nvidia=has_nvidia)
    extra = {k: v for k, v in env.items() if os.environ.get(k) != v}
    say(f"- launch_env (nvidia={has_nvidia}) añade: {extra}")
    proc = subprocess.Popen(["ollama", "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    up = False
    for _ in range(40):
        time.sleep(0.5)
        try:
            http("/api/tags", timeout=2)
            up = True
            break
        except Exception:                                     # noqa: BLE001
            pass
    say(f"- `ollama serve` con ese entorno: {'responde' if up else 'NO responde en 20 s'}")
    proc.terminate()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--model", default="qwen3:8b")
    ap.add_argument("--small-model", default="qwen3:4b")
    ap.add_argument("--embed", default="nomic-embed-text")
    ap.add_argument("--skip-pytest", action="store_true")
    a = ap.parse_args()
    say(f"# Verificación en PC — {time.strftime('%Y-%m-%d %H:%M')}")
    names = step_env(a)
    if not a.skip_pytest:
        step_pytest()
    step_keyring()
    if names:
        step_matryoshka(a, names)
        if not a.quick:
            step_evals(a, names)
            step_reliability(a, names)
            step_numctx(a, names)
    step_launch()
    if _SERVER is not None:
        _SERVER.terminate()
    (OUT / "verify-pc.md").write_text("\n".join(LOG) + "\n", encoding="utf-8")
    say(f"\nInforme guardado en {OUT / 'verify-pc.md'}")


if __name__ == "__main__":
    main()
