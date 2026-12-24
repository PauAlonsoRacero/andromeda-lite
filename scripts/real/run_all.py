"""scripts/real/run_all.py — orquestador del kit de pruebas reales.

    python -m scripts.real.run_all --profile quick|full --models a,b --out DIR [--only m1,m2] [--skip m3] [--fake] [--resume]
                                   [--baseline DIR] [--module-timeout MIN] [--no-bundle] [--list] [--package scripts.real]

Descubre los módulos por nombre con importlib (los ausentes quedan «omitido»), respeta `needs` (Ollama, navegador/Playwright, llama.cpp, LibreOffice:
si falta algo, «omitido» con la instrucción exacta), ejecuta cada módulo en un subproceso propio y aislado (timeout por módulo, limpieza del grupo de
procesos), en orden seguro: entorno → ollama → decisiones → agente → artefactos → instalación → UI → rendimiento. Muestra los tiempos estimados antes de
empezar, es reanudable (--resume) y al final llama a analyze (REPORT.md/json) y a bundle (zip anonimizado).
Estado en DIR/run_all.json; log de cada módulo en DIR/logs/<módulo>.log. Código de salida: 0 si todo corrió (aunque haya fallos de medición), 1 si algún
módulo se rompió o agotó el tiempo, 2 si el uso es incorrecto.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import pkgutil
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ORDEN = [
    "env_check",
    "ollama_caps", "ollama_perf", "kv_prefix", "tool_calling", "structured_out",
    "decide_bank", "decide_calibrate", "decide_thresholds", "decide_robust", "decide_cascade",
    "agent_tasks", "injection", "code_index_real",
    "artifacts_real",
    "install_real", "mcp_real", "llamacpp_real", "packaging_smoke",
    "ui_e2e",
    "perf_system",
]
NO_MODULOS = {"rt", "rt_fake", "run_all", "analyze", "bundle", "__init__"}
DEFAULT_EST = {"quick": 5, "full": 30}


# ── comprobación de requisitos (needs) ───────────────────────────────────────────────────────────────────────────
def _ollama_vivo(base: str) -> bool:
    try:
        with urllib.request.urlopen(base.rstrip("/") + "/api/version", timeout=3) as r:      # noqa: S310
            return r.status == 200
    except Exception:                                                                       # noqa: BLE001
        return False


def _playwright() -> bool:
    try:
        from scripts.real._r4 import has_playwright
        return has_playwright()[0]
    except Exception:                                                                       # noqa: BLE001
        return False


def requisito(need: str, base_url: str, fake: bool) -> tuple[bool, str]:
    """(cumplido, instrucción exacta si no). Las claves desconocidas se ignoran (cumplidas)."""
    n = need.lower()
    if "ollama" in n:
        if fake:
            return True, ""
        return (_ollama_vivo(base_url), f"Ollama no responde en {base_url}: ejecuta `ollama serve` (o abre la app Ollama) y comprueba con `curl {base_url}/api/version`. Para validar el kit sin Ollama usa --fake.")
    if any(k in n for k in ("browser", "playwright", "chromium", "navegador")):
        ok = _playwright()
        return ok, "" if ok else "falta Playwright/Chromium: `pip install playwright && python -m playwright install chromium` (o `npx playwright install chromium` si usas Node)."
    if "llama" in n and ("cpp" in n or "server" in n or n.strip() == "llama"):
        ok = bool(shutil.which("llama-server") or shutil.which("llama-cli"))
        return ok, "" if ok else "falta llama.cpp: `brew install llama.cpp` (macOS) y comprueba `llama-server --version`."
    if "libreoffice" in n or "soffice" in n:
        ok = bool(shutil.which("soffice") or Path("/Applications/LibreOffice.app").exists())
        return ok, "" if ok else "falta LibreOffice: `brew install --cask libreoffice` (opcional)."
    return True, ""


# ── descubrimiento ────────────────────────────────────────────────────────────────────────────────────────────
def descubrir(package: str = "scripts.real") -> tuple[dict, dict]:
    """({nombre: MODULE}, {nombre: motivo de ausencia/imposible de importar}). Tolera ausentes y módulos rotos."""
    found, ausentes = {}, {}
    try:
        pkg = importlib.import_module(package)
        paths = list(getattr(pkg, "__path__", []))
    except ImportError as e:
        return {}, {n: f"no se puede importar el paquete {package}: {e}" for n in ORDEN}
    nombres = {m.name for m in pkgutil.iter_modules(paths) if not m.name.startswith("_") and m.name not in NO_MODULOS}
    for n in sorted(nombres | set(ORDEN)):
        if n not in nombres:
            ausentes[n] = "módulo aún no existe en scripts/real/ (otro agente/versión): se omite"
            continue
        try:
            mod = importlib.import_module(f"{package}.{n}")
        except Exception as e:                                                              # noqa: BLE001
            ausentes[n] = f"no se pudo importar ({type(e).__name__}: {str(e)[:120]})"
            continue
        meta = getattr(mod, "MODULE", None)
        if isinstance(meta, dict) and callable(getattr(mod, "main", None)):
            found[n] = meta
        else:
            ausentes[n] = "sin MODULE/main() según la convención"
    return found, ausentes


def orden_seguro(nombres) -> list[str]:
    ns = list(nombres)
    return [n for n in ORDEN if n in ns] + sorted(n for n in ns if n not in ORDEN)


def estimar(meta: dict, perfil: str) -> float:
    e = meta.get("est_minutes")
    if isinstance(e, dict):
        return float(e.get(perfil, e.get("quick", DEFAULT_EST[perfil])))
    return float(e) if isinstance(e, (int, float)) else float(DEFAULT_EST[perfil])


# ── ejecución ───────────────────────────────────────────────────────────────────────────────────────────────────
def _matar_grupo(p: subprocess.Popen) -> None:
    try:
        os.killpg(p.pid, signal.SIGTERM)
        p.wait(8)
    except (ProcessLookupError, PermissionError, OSError, subprocess.TimeoutExpired):
        try:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait(5)
        except (ProcessLookupError, PermissionError, OSError, subprocess.TimeoutExpired):
            pass


def ejecutar(nombre: str, package: str, out: Path, a, timeout_s: float) -> dict:
    cmd = [sys.executable, "-m", f"{package}.{nombre}", "--out", str(out), "--profile", a.profile, "--seed", str(a.seed)]
    if a.fake:
        cmd.append("--fake")
    if a.models:
        cmd += ["--models", a.models]
    if a.n is not None:
        cmd += ["--n", str(a.n)]
    if a.base_url:
        cmd += ["--base-url", a.base_url]
    logd = out / "logs"
    logd.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO), str(REPO / "backend"), os.environ.get("PYTHONPATH", "")]).rstrip(os.pathsep),
           "PYTHONUNBUFFERED": "1"}
    with open(logd / f"{nombre}.log", "w", encoding="utf-8") as lf:
        lf.write("$ " + " ".join(cmd) + "\n")
        lf.flush()
        p = subprocess.Popen(cmd, cwd=REPO, env=env, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            rc = p.wait(timeout=timeout_s)
            estado = "hecho" if rc in (0, 1) else ("entorno" if rc == 2 else "error")
        except subprocess.TimeoutExpired:
            _matar_grupo(p)
            rc, estado = None, "timeout"
        except BaseException:                                  # Ctrl+C / SIGTERM al orquestador: no dejar el módulo huérfano
            _matar_grupo(p)
            raise
        finally:
            if p.poll() is None:
                _matar_grupo(p)
    r = {"estado": estado, "rc": rc, "segundos": round(time.time() - t0, 1)}
    if estado in ("entorno", "error", "timeout"):
        try:
            tail = (logd / f"{nombre}.log").read_text("utf-8", "replace").strip().splitlines()[-3:]
        except OSError:
            tail = []
        r["motivo"] = ("tiempo agotado (%d min)" % (timeout_s // 60) if estado == "timeout" else " | ".join(tail)[:300])
        if estado == "entorno":
            r["estado"] = "omitido"
            r["motivo"] = "el módulo pidió un entorno que falta: " + r["motivo"]
    return r


def _guardar(out: Path, estado: dict) -> None:
    (out / "run_all.json").write_text(json.dumps(estado, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="run_all", description=__doc__.splitlines()[0])
    ap.add_argument("--profile", choices=["quick", "full"], default="quick")
    ap.add_argument("--models", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--only", default="", help="módulos separados por comas")
    ap.add_argument("--skip", default="")
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--baseline", default=None)
    ap.add_argument("--n", type=int, default=None)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--base-url", default="http://127.0.0.1:11434")
    ap.add_argument("--module-timeout", type=float, default=None, help="minutos máx. por módulo (def.: 3×estimado + 5)")
    ap.add_argument("--no-bundle", action="store_true")
    ap.add_argument("--list", action="store_true", help="solo lista módulos, requisitos y tiempos")
    ap.add_argument("--package", default="scripts.real")
    a = ap.parse_args(argv)
    def _term(signum, frame):                                  # SIGTERM → mismo camino que Ctrl+C (limpia el hijo y guarda el estado)
        raise KeyboardInterrupt
    try:
        signal.signal(signal.SIGTERM, _term)
    except (ValueError, OSError):
        pass
    sys.path[:0] = [p for p in (str(REPO), str(REPO / "backend")) if p not in sys.path]
    found, ausentes = descubrir(a.package)
    only = [x.strip() for x in a.only.split(",") if x.strip()]
    skip = {x.strip() for x in a.skip.split(",") if x.strip()}
    desconocidos = [x for x in only + sorted(skip) if x not in found and x not in ausentes]
    if desconocidos:
        print(f"[run_all] módulos desconocidos: {desconocidos}. Disponibles: {', '.join(orden_seguro(list(found) + list(ausentes)))}", file=sys.stderr)
        return 2
    seleccion = [n for n in orden_seguro(list(found) + list(ausentes)) if (not only or n in only) and n not in skip]
    plan, omitidos = [], {}
    for n in seleccion:
        if n in ausentes:
            omitidos[n] = ausentes[n]
            continue
        faltan = [requisito(nd, a.base_url, a.fake) for nd in (found[n].get("needs") or [])]
        faltan = [m for ok, m in faltan if not ok]
        if faltan:
            omitidos[n] = " ".join(faltan)
        else:
            plan.append(n)
    tot = sum(estimar(found[n], a.profile) for n in plan)
    print(f"[run_all] perfil {a.profile}{' (FAKE)' if a.fake else ''} · {len(plan)} módulos · tiempo estimado ≈ {tot:.0f} min")
    for n in plan:
        print(f"   {n:20s} ~{estimar(found[n], a.profile):4.0f} min   {found[n].get('help', '')[:90]}")
    for n, m in omitidos.items():
        print(f"   {n:20s} OMITIDO: {m[:150]}")
    if a.list:
        return 0
    out = Path(a.out) if a.out else REPO / "test-results" / "real" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    estado = {"inicio": datetime.now().isoformat(timespec="seconds"), "perfil": a.profile, "fake": a.fake, "modelos": a.models, "modulos": {}}
    previo = {}
    if a.resume and (out / "run_all.json").is_file():
        try:
            previo = json.loads((out / "run_all.json").read_text("utf-8")).get("modulos", {})
        except ValueError:
            previo = {}
    for n, m in omitidos.items():
        estado["modulos"][n] = {"estado": "omitido", "motivo": m}
    _guardar(out, estado)
    rotos = 0
    for i, n in enumerate(plan, 1):
        if a.resume and previo.get(n, {}).get("estado") == "hecho" and (out / f"{n}.summary.json").is_file():
            estado["modulos"][n] = {**previo[n], "reanudado": True}
            print(f"[{i}/{len(plan)}] {n}: ya completo, se salta (--resume)")
            continue
        tmo = (a.module_timeout if a.module_timeout else 3 * estimar(found[n], a.profile) + 5) * 60
        print(f"[{i}/{len(plan)}] {n} (límite {tmo / 60:.0f} min) ...", flush=True)
        try:
            r = ejecutar(n, a.package, out, a, tmo)
        except KeyboardInterrupt:
            estado["modulos"][n] = {"estado": "interrumpido", "rc": None, "segundos": None, "motivo": "interrumpido por el usuario (repite con --resume)"}
            _guardar(out, estado)
            print(f"[run_all] interrumpido en {n}: repite el mismo comando con --resume", file=sys.stderr)
            return 130
        estado["modulos"][n] = r
        rotos += r["estado"] in ("error", "timeout")
        print(f"      → {r['estado']} (rc={r['rc']}) en {r['segundos']} s" + (f" · {r.get('motivo', '')[:120]}" if r.get("motivo") else ""), flush=True)
        _guardar(out, estado)
    estado["fin"] = datetime.now().isoformat(timespec="seconds")
    _guardar(out, estado)
    from scripts.real import analyze, bundle
    ar = [str(out)] + (["--baseline", a.baseline] if a.baseline else [])
    analyze.main(ar)
    if not a.no_bundle:
        bundle.main([str(out)])
    print(f"[run_all] terminado: {out}/REPORT.md")
    return 1 if rotos else 0


if __name__ == "__main__":
    sys.exit(main())
