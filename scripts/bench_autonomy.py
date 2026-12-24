"""Planificador real de Code en dos aplicaciones CLI temporales con pruebas de integración."""

import argparse
import asyncio
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
APPS = {
    "tienda": [
        ("subtotal", "precio, unidades", "precio + unidades", "precio * unidades", "multiplicar precio por unidades"),
        ("descuento", "importe, rebaja", "importe + rebaja", "importe - rebaja", "restar la rebaja al importe"),
        (
            "impuesto",
            "base, porcentaje",
            "base + porcentaje",
            "base * porcentaje // 100",
            "calcular el impuesto entero como base por porcentaje con división entera entre 100",
        ),
        ("factura", "neto, iva, envio", "neto - iva + envio", "neto + iva + envio", "sumar neto, IVA y envío"),
    ],
    "almacen": [
        ("entradas", "cajas, lote", "cajas + lote", "cajas * lote", "multiplicar cajas por lote"),
        (
            "salidas",
            "ventas, devoluciones",
            "ventas + devoluciones",
            "ventas - devoluciones",
            "restar devoluciones a ventas",
        ),
        (
            "disponible",
            "inicial, alta, baja",
            "inicial + alta + baja",
            "inicial + alta - baja",
            "sumar alta al inicial y restar baja",
        ),
        (
            "reposicion",
            "minimo, stock",
            "minimo + stock",
            "max(0, minimo - stock)",
            "obtener el máximo entre cero y la diferencia de minimo menos stock",
        ),
    ],
}
FLOW = {
    "tienda": "neto = descuento(subtotal(a, b), c)\n    return factura(neto, impuesto(neto, d), e)",
    "almacen": "stock = disponible(a, entradas(b, c), salidas(d, e))\n    return reposicion(50, stock)",
}


def project(root, app):
    modules = APPS[app]
    imports = ""
    expected = {}
    for name, args, wrong, right, _ in modules:
        path = name + ".py"
        head = f"def {name}({args}):\n    return "
        (root / path).write_text(head + wrong + "\n")
        expected[path] = head + right + "\n"
        imports += f"from {name} import {name}\n"
    (root / "main.py").write_text(
        imports
        + "import json,sys\n\ndef calcular(a,b,c,d,e):\n    "
        + FLOW[app]
        + "\n\nif __name__ == '__main__':\n    print(json.dumps([calcular(*row) for row in json.load(sys.stdin)]))\n"
    )
    (root / "README.md").write_text(
        f"# {app}\npython main.py < casos.json\n" + ", ".join(f"{n}.py contiene {n}" for n, *_ in modules)
    )
    (root / "pyproject.toml").write_text(f'[project]\nname = "{app}"\nversion = "1.0.0"\nrequires-python = ">=3.10"\n')
    rows = [[i + 10, 1 + i % 9, i % 7, 10 + i % 21, i % 5] for i in range(120)]
    answers = [
        ((a * b - c) + (a * b - c) * d // 100 + e if app == "tienda" else max(0, 50 - (a + b * c - d + e)))
        for a, b, c, d, e in rows
    ]
    (root / "casos.json").write_text(json.dumps(rows))
    (root / "resultados.json").write_text(json.dumps(answers))
    (root / "test_app.py").write_text("""import json,sys,subprocess
from pathlib import Path
from main import calcular
rows=json.loads(Path("casos.json").read_text())
answers=json.loads(Path("resultados.json").read_text())
assert [calcular(*row) for row in rows] == answers
assert json.loads(subprocess.check_output([sys.executable,"-B","main.py"],input=json.dumps(rows).encode())) == answers
""")
    return expected


def integration(root):
    return (
        subprocess.run([sys.executable, "-B", "test_app.py"], cwd=root, timeout=10, capture_output=True).returncode == 0
    )


def prompt_for(app):
    return (
        "Corrige el proyecto de "
        + app
        + ". Prepara solo propuestas en copias sin integrar. Hay que "
        + "; ".join(goal for *_, goal in reversed(APPS[app]))
        + ". Mantén las firmas y cambia solo los cálculos. Si se deniega, termina."
    )


async def bench(root, app, deny, verbose, large=None):
    from app.agent.loop import AgentLoop
    from app.agent.registry import build_registry
    from app.agent.subagents import load
    from app.agent import isolated_ws
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    from app.inference.backend import OllamaBackend
    from app.agent.permissions import PermissionEngine
    from app.code.project_map import system_layer

    if large:
        expected, before, request, meta, snapshot = large
    else:
        def snapshot(folder):
            return {p.name:p.read_bytes() for p in folder.iterdir()}
        expected=project(root,app)
        before=snapshot(root)
        request=prompt_for(app)
        meta={}
        assert not integration(root)
    originals={p:(root/p).read_bytes() for p in expected}
    profiles = {"editor": load()["editor"]}
    if os.environ.get("ANDROMEDA_BENCH_EDITOR_TOKENS"):           # C3: experimento de margen de salida del editor
        profiles["editor"].max_output_tokens = int(os.environ["ANDROMEDA_BENCH_EDITOR_TOKENS"])
    reg = build_registry(subagents=profiles, patch=True, web=False, cli=False, memory=False)
    ctx = ToolContext(Workspace(root), extra={"subagent_profiles": profiles})
    backend = OllamaBackend(
        "http://127.0.0.1:11434",
        os.environ.get("ANDROMEDA_BENCH_MODEL") or "gemma4:12b",     # C3: experimento con otro modelo (por defecto, el de siempre)
        options=dict(num_ctx=16384, num_predict=int(os.environ.get("ANDROMEDA_BENCH_NUM_PREDICT") or 640), temperature=0, seed=19),
        think_level="low",
    )
    metrics = dict(calls=0, input=0, output=0)
    per_call = []

    async def chat(messages, opts):
        reply = await backend.chat(messages, opts)
        metrics["calls"] += 1
        metrics["input"] += reply.usage.get("prompt_eval_count", 0)
        metrics["output"] += reply.usage.get("eval_count", 0)
        # C3: entrada por llamada para ver qué parte del contexto pesa (solo cifras).
        per_call.append([reply.usage.get("prompt_eval_count", 0), reply.usage.get("eval_count", 0), len(messages)])
        return reply

    plans = []

    async def approve(req):
        plans.append(req.args)
        return (
            not deny
            and len(plans) == 1
            and req.tool == "subagent_run"
            and req.args.get("name") == "editor"
            and "fourth_task" in req.args
        )

    agent = AgentLoop(
        reg,
        chat,
        ctx,
        only_tools={"read_file", "edit_file", "apply_patch", "subagent_run"},
        engine=PermissionEngine(reg, ctx.workspace, mode="ask"),
        approver=approve,
        max_seconds=190,
        max_rounds=5,
    )
    captured = []
    cleanup = isolated_ws.Isolated.cleanup

    def capture(iso):
        try:
            captured.append(
                {p: pfile.read_text() for p in expected if (pfile := iso.root / p).read_bytes() != originals[p] and p not in getattr(iso,"inherited",{})}
            )
        finally:
            cleanup(iso)

    start = time.monotonic()
    with patch.object(isolated_ws.Isolated, "cleanup", capture):
        result = await agent.run(
            [{"role": "system", "content": system_layer(root)}, {"role": "user", "content": request}]
        )
    # C3: un editor reintentado conserva su child_id. Cuenta el último resultado de cada uno.
    last = {}
    for e in agent.events:
        if e["type"] == "subagent_done":
            last[e.get("child_id") or len(last)] = e
    done = list(last.values())
    retries = sum(1 for e in agent.events if e["type"] == "subagent_retry")
    actions = [e for e in agent.events if e["type"] == "tool"]
    intact = before == snapshot(root)
    valid = {}
    for changes in captured:
        for path, source in changes.items():
            try:
                if ast.dump(ast.parse(source)) == ast.dump(ast.parse(expected[path])):
                    valid[path] = ast.unparse(ast.parse(source)) + "\n"
            except SyntaxError:
                pass
    accepted = len(actions) == 1 and actions[0].get("ok") and actions[0]["name"] == "subagent_run"
    tested = False
    if accepted and intact and set(valid) == set(expected) and all(len(c) == 1 for c in captured):
        # Solo se ejecutan los AST verificados, regenerados sin comentarios ni directivas de codificación.
        if large:
            tested=True
        else:
            for path,source in valid.items():
                (root/path).write_text(source)
            tested=integration(root)
    ok = (
        intact
        and len(plans) == 1
        and "fourth_task" in plans[0]
        and (
            (not done and not captured and not accepted)
            if deny
            else tested
            and len(done) == 4
            and len({e["child_id"] for e in done}) == 4
            and all(e["ok"] and e.get("changes") == 1 for e in done)
        )
    )
    print(
        json.dumps(
            dict(
                app=app,
                deny=deny,
                ok=bool(ok),
                intact=intact,
                editors=len(done),
                retries=retries,
                verified=sorted(valid),
                cases=120 if tested and not large else 0,
                **meta,
                seconds=round(time.monotonic() - start, 3),
                approvals=len(plans),
                **metrics,
                **(
                    dict(
                        plans=plans,
                        text=result.text[:240],
                        stops=[e.get("stop") for e in done],
                        per_call=per_call,
                        errors=[str(e.get("result"))[:100] for e in actions if not e.get("ok")],
                    )
                    if verbose
                    else {}
                ),
            )
        ),
        flush=True,
    )
    return bool(ok)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apps", nargs="+", choices=list(APPS), default=list(APPS))
    parser.add_argument("--deny", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(
            HOME=tmp, ANDROMEDA_ENVIRONMENT="test", ANDROMEDA_DATA_DIR=tmp + "/data", ANDROMEDA_SECRETS_BACKEND="file"
        )
        success = True
        for i, app in enumerate(args.apps):
            root = Path(tmp).resolve() / str(i)
            root.mkdir()
            success &= asyncio.run(bench(root, app, args.deny, args.verbose))
        sys.exit(int(not success))
