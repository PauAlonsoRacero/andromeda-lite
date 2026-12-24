"""Pruebas reproducibles para una copia local. No inicia la app ni descarga modelos."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "frontend"
SUITES = {
    "carga": ["test_carga21.py", "test_studio_cli.py", "test_delegation22.py"],
    "entornos": ["test_art2*.py", "test_entornos_18dic.py", "test_ui7_regressions.py"],
    "prompt": ["test_improve_13.py"],
    "equipo": ["test_auto25.py", "test_pipeline24.py", "test_code_pair23.py", "test_har_a07_subagente_escritor.py", "test_*subagent*.py", "test_delegation22.py"],
    "code": ["test_code*.py"],
    "orquestador": ["test_orq*.py"],
    "sesion": ["test_session*.py", "test_eventlog_141.py", "test_progress*.py"],
    "sugerencias": ["test_install_suggest_15dic.py", "test_suggest_13.py"],
    "resiliencia": ["test_*cancel*.py", "test_*backup*.py", "test_*version_store*.py", "test_*durable*.py", "test_*integrity*.py", "test_*migrations*.py", "test_*concurrencia*.py"],
    "privacidad": ["test_*incognito*.py", "test_*consent*.py", "test_*policy*.py", "test_*diagnostico*.py", "test_*capabilities*.py"],
    "agente": ["test_agent_*.py", "test_loop*.py", "test_tool_budget*.py", "test_tool_guard*.py", "test_agent20.py"],
    "memoria": ["test_*memory*.py", "test_*memoria*.py", "test_ui6.py"],
    "controles": ["test_*permissions*.py", "test_*privacy*.py", "test_*redact*.py", "test_*aislamiento*.py", "test_har*modo*.py", "test_*permission*.py", "test_*confir*.py"],
    "rendimiento": ["test_*perf*.py", "test_*quality*.py", "test_*latency*.py", "test_*metrics*.py"],
    "ajustes": ["test_*settings*.py", "test_*config*.py"],
    "cli": ["test_cli_13_subset.py", "test_cli_runtime_13.py", "test_mcp_serve_13.py", "test_studio_cli.py", "test_settings_merge_phase12.py", "test_v10_vis11_i18n.py"],
    "navegador": ["test_e2e_progress.py", "test_e2e_session.py", "test_e2e_entornos18.py", "test_e2e_studio19.py", "test_e2e_studio.py", "test_e2e_ui7_workspaces.py"],
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choices = ["doctor", "rapido", "ui", "lint", "build", *SUITES]
    parser.add_argument("suites", nargs="+", choices=choices + ["todo", "cli-ui"])
    parser.add_argument("--json", action="store_true", help="Resumen y últimas líneas de cada prueba")
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    runs = []
    # Una comprobación conjunta siempre recompila para no validar un dist obsoleto.
    selected = choices if "todo" in args.suites else args.suites
    steps = []
    for suite in selected:
        steps.extend(["build", "cli", "entornos", "navegador"] if suite == "cli-ui" else [suite])
    for name in steps:
        if name == "navegador" and any(r["suite"] == "build" and r["exit"] for r in runs):
            runs.append({"suite": name, "exit": 1, "detalle": "Compilación fallida, no se usa el frontend anterior"})
            continue
        cwd = UI
        start = time.monotonic()
        if name == "doctor":
            data = {"python": sys.version.split()[0], "node": shutil.which("node"), "npm": shutil.which("npm"),
                    "vite": (UI / "node_modules/.bin/vite").exists(), "frontend": (UI / "dist/index.html").exists()}
            runs.append({"suite": name, "exit": int(not all(data.values())), "detalle": data})
            continue
        if name in SUITES:
            cwd = ROOT
            files = sorted({str(p.relative_to(ROOT)) for glob in SUITES[name] for p in (ROOT / "tests").glob(glob)})
            if not files:
                parser.error("No se encuentran las pruebas " + name)
            cmd = [sys.executable, "-m", "pytest", "-q", *(["-m", "e2e"] if name == "navegador" else []), *files]
        elif name in ("rapido", "ui"):
            files = ["test/**/*.test.mjs"] if name == "ui" else [
                "test/" + s + ".test.mjs" for s in ("entornos18", "art2_collab", "progress", "ux007_008_014", "ame_agent_store")]
            cmd = ["node", "--test", "--test-timeout=30000", *files]
        else:
            cmd = ["npm", "run", name]
        try:
            result = subprocess.run(cmd, cwd=cwd, timeout=args.timeout, capture_output=args.json, text=True, check=False)
            code, tail = result.returncode, ((result.stdout or "") + (result.stderr or ""))[-2500:]
        except (OSError, subprocess.TimeoutExpired) as exc:
            code, tail = 1, str(exc)
        runs.append({"suite": name, "exit": code, "seconds": round(time.monotonic() - start, 2), "tail": tail})
    print(json.dumps(runs, ensure_ascii=False, indent=2))
    return int(any(r["exit"] for r in runs))


if __name__ == "__main__":
    sys.exit(main())
