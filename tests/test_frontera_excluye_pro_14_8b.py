"""14.8 (2.ª parte) — Lite no carga ni empaqueta los módulos exclusivos de Pro; con Pro sí."""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRO_ONLY = ("app.routes.lab", "app.routes.mlops", "app.routes.orchestra_eval")
PRO_LAZY = ("app.core.executor_multi", "app.execution.specialist_batch")      # se importa de forma perezosa solo cuando hay varios especialistas (Pro)


def _cargar(edicion):
    forzar = "ed.resolve_edition = lambda: 'pro'" if edicion == "pro" else "pass"     # este paquete fija Lite: Pro se simula
    code = (
        "import sys; sys.path.insert(0, 'backend')\n"
        "import app.editions as ed\n"
        + forzar + "\n"
        "from app import create_app\n"
        "app = create_app()\n"
        f"print(','.join(m for m in {PRO_ONLY!r} if m in sys.modules))\n"
        "ps = app.openapi()['paths']\n"
        "print(','.join(sorted({x.split('/')[2] for x in ps if x.count('/') >= 2 and x.split('/')[2] in ('lab','mlops','orchestra')})))\n"
    )
    env = {**os.environ}
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-1500:]
    cargados, rutas = (["", ""] + r.stdout.splitlines())[-2:]
    return set(filter(None, cargados.split(","))), set(filter(None, rutas.split(",")))


def test_lite_no_carga_ni_registra_los_modulos_de_pro():
    cargados, rutas = _cargar("lite")
    assert not cargados, cargados
    assert not rutas, rutas


def test_pro_si_los_carga_y_los_registra():
    cargados, rutas = _cargar("pro")
    assert set(PRO_ONLY) <= cargados, cargados
    assert {"lab", "mlops", "orchestra"} <= rutas, rutas


def test_el_spec_de_lite_los_excluye_y_el_de_pro_no():
    spec = (ROOT / "build_desktop.spec").read_text(encoding="utf-8")
    assert all(m in spec for m in PRO_ONLY + PRO_LAZY)
    assert re.search(r'BUILD_EDITION\s*=\s*os\.environ\.get\("ANDROMEDA_BUILD_EDITION",\s*"lite"\)', spec)   # Lite por defecto
    assert "excludes=_excludes" in spec and "!= \"pro\"" in spec


def test_ningun_modulo_de_lite_importa_los_de_pro_al_cargar():
    import ast
    for p in (ROOT / "backend" / "app").rglob("*.py"):
        rel = p.relative_to(ROOT / "backend").with_suffix("")
        modulo = ".".join(rel.parts)
        if modulo in PRO_ONLY or modulo in PRO_LAZY:
            continue
        for n in ast.parse(p.read_text(encoding="utf-8")).body:          # solo nivel de módulo: los lazy están permitidos
            nombres = [a.name for a in n.names] if isinstance(n, ast.Import) else \
                      [(n.module or "") + "." + a.name for a in n.names] + [n.module or ""] if isinstance(n, ast.ImportFrom) and not n.level else []
            for nom in nombres:
                assert not any(nom == m or nom.startswith(m + ".") for m in PRO_ONLY + PRO_LAZY), (modulo, nom)


def test_executor_sin_modulo_pro_ejecuta_solo_el_primero(monkeypatch):
    """Lite empaquetado (sin executor_multi): varios especialistas → solo el primero, sin romper."""
    import asyncio
    import sys
    from types import SimpleNamespace
    sys.path.insert(0, str(ROOT / "backend"))
    from app.core import executor
    monkeypatch.setitem(sys.modules, "app.execution.specialist_batch", None)           # simula ausencia (ImportError)
    llamados = []

    async def falso(spec, prompt, config):
        llamados.append(spec.id)
        return {"specialist_id": spec.id, "content": "ok", "success": True, "latency_ms": 1.0}
    monkeypatch.setattr(executor, "_call_specialist", falso)
    sp = [SimpleNamespace(id="a", model_name="m", name="A"), SimpleNamespace(id="b", model_name="m", name="B")]
    res = asyncio.run(executor.execute_specialists(sp, "hola", "x", {}))
    assert llamados == ["a"] and len(res) == 1 and res[0]["success"]
