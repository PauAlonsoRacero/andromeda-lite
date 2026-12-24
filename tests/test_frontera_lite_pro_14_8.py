"""Frontera Lite/Pro (docs/FRONTERA-LITE-PRO.md): en Lite, lo de Pro no responde ni crece."""
import ast
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "backend" / "app"
PRO_MODULES = {"app.core.merger", "app.core.executor", "app.specialists.registry", "app.core.classifier"}

# Importadores que YA existían el 30-oct-2026 (deuda conocida: se reduce al ocultar tras la edición). Esta lista NO puede crecer.
BASELINE = {
    "execution/specialist_batch.py",  # Pro: excluido del instalable Lite
    "control_plane/chat.py", "harness/chat_stream.py", "execution/specialists.py", "routes/chat.py", "routes/models.py", "__init__.py",
    "specialists/registry.py",
}


def _importers():
    out = set()
    for f in APP.rglob("*.py"):
        if "__pycache__" in f.parts:
            continue
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for n in ast.walk(tree):
            mods = [n.module] if isinstance(n, ast.ImportFrom) and n.module else [a.name for a in n.names] if isinstance(n, ast.Import) else []
            if any(m in PRO_MODULES or any(m.startswith(p + ".") for p in PRO_MODULES) for m in mods):
                out.add(f.relative_to(APP).as_posix())
    return out


def test_pro_modules_importers_do_not_grow():
    extra = _importers() - BASELINE
    assert not extra, f"Módulos de Lite que importan código de Pro (no permitido, ver docs/FRONTERA-LITE-PRO.md): {sorted(extra)}"


@pytest.mark.parametrize("path", ["/api/chat/evaluate", "/api/chat/benchmark"])
@pytest.mark.asyncio
async def test_pro_only_endpoints_404_in_lite(app_client, path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_EDITION", "lite")
    r = await app_client.post(path, json={"prompt": "x", "response": "y", "prompts": ["x"]})
    assert r.status_code == 404
