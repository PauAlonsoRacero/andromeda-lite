"""UI-06 — guía de tareas: ≥ 10 tareas, textos en los 6 idiomas, cada ejemplo usa una herramienta que existe y FUNCIONA (se ejecuta aquí),
y los puntos de entrada enlazan a tareas que existen. Lo que NO se prueba: que el modelo elija esa herramienta (depende del modelo)."""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TAREAS = json.loads((ROOT / "frontend/src/services/guidetasks.json").read_text(encoding="utf-8"))["tasks"]
LANGS = ["es", "en", "de", "zh", "fr", "ca"]


def _claves(lang):
    t = (ROOT / f"frontend/src/i18n/{lang}.js").read_text(encoding="utf-8")
    return {m.group(1): m.group(2) for m in re.finditer(r"^\s*'([\w.]+)':\s*(.+?),?\s*$", t, re.M)}


@pytest.fixture(scope="module")
def i18n():
    return {l: _claves(l) for l in LANGS}


def test_hay_al_menos_diez_tareas_con_ids_unicos():
    ids = [k["id"] for k in TAREAS]
    assert len(ids) >= 10 and len(set(ids)) == len(ids)
    for k in TAREAS:
        assert k["needs"] in ("none", "file", "project", "net") and k["tab"] in ("chat", "artifacts", "projects")


def test_textos_completos_en_seis_idiomas(i18n):
    for k in TAREAS:
        claves = [f"guide2.{k['id']}_t", f"guide2.{k['id']}_d", f"guide2.{k['id']}_l"] + ([f"guide2.{k['id']}_p"] if k["prompt"] else [])
        for c in claves:
            for l in LANGS:
                assert i18n[l].get(c, "").strip("'\" "), (c, l)
        assert not k["prompt"] or f"guide2.{k['id']}_p" in i18n["es"]
        if not k["prompt"]:
            assert f"guide2.{k['id']}_p" not in i18n["es"], "un ejemplo no probable con un clic no debe tener prompt"
    for c in ["guide2.tasks_t", "guide2.search", "guide2.none", "guide2.limit", "guide2.open_task", "guide2.go_artifacts", "guide2.go_projects"] + [f"guide2.needs_{n}" for n in ("none", "file", "project", "net")]:
        for l in LANGS:
            assert i18n[l].get(c), (c, l)


def test_los_prompts_probables_se_traducen_no_se_copian(i18n):
    for k in TAREAS:
        if k["prompt"]:
            c = f"guide2.{k['id']}_p"
            assert len({i18n[l][c] for l in LANGS}) == 6, c


def test_las_herramientas_de_cada_ejemplo_existen():
    from app.agent.registry import build_registry
    nombres = set(build_registry().names())
    for k in TAREAS:
        assert k["tools"] and set(k["tools"]) <= nombres, k["id"]


def test_cada_ejemplo_funciona_con_su_herramienta(tmp_path, monkeypatch):
    """Ejecuta de verdad la herramienta de cada tarea que se puede probar sin red ni modelo."""
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    (ws_dir / "ventas.csv").write_text("mes,importe\nene,10\nfeb,32\n", encoding="utf-8")
    (ws_dir / "informe.md").write_text("# Informe\n\nEl plazo es el viernes.\n", encoding="utf-8")
    from app.agent.registry import build_registry
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    reg = build_registry()
    from app.agent.plan import PlanStore
    from app.memory.profile import MemoryProfile
    ctx = ToolContext(workspace=Workspace(root=ws_dir), extra={"memory_profile": MemoryProfile(tmp_path / "perfil.json"), "plan_store": PlanStore(None), "conv_id": "guia"})
    ejecutadas = 0
    for k in TAREAS:
        last = ""
        for paso in k["check"]:
            args = json.loads(json.dumps(paso["args"]).replace("$LAST_ID", last))
            out = reg.get(paso["tool"]).handler(ctx, args)
            assert out and not str(out).lower().startswith("error"), (k["id"], out)
            if "id=" in str(out):
                last = str(out).split("id=")[1].split()[0]
            ejecutadas += 1
    assert ejecutadas >= 10
    assert (ws_dir / "guia-backup.md").exists() and (ws_dir / "demo.pptx").exists() and (ws_dir / "informe.docx").exists()
    assert "fecha límite" in (ws_dir / "informe.md").read_text(encoding="utf-8")


def test_las_tareas_sin_comprobacion_son_las_que_necesitan_red_o_proyecto():
    sin = {k["id"] for k in TAREAS if not k["check"]}
    assert sin == {"project_docs", "web"}          # búsqueda web (red) y búsqueda en un proyecto con documentos indexados: no se ejecutan aquí


def test_puntos_de_entrada_enlazan_a_tareas_que_existen():
    ids = {k["id"] for k in TAREAS}
    esperado = {"ArtifactsPanel.jsx": {"whiteboard_flow", "doc_versions"}, "ProjectsPanel.jsx": {"project_docs"}}
    for f, tareas in esperado.items():
        txt = (ROOT / "frontend/src/components" / f).read_text(encoding="utf-8")
        linea = next(l for l in txt.splitlines() if "<GuideLink" in l and "import" not in l)
        usadas = set(re.findall(r"[a-z_]+", linea.split("task=")[1])) & ids
        assert usadas == tareas, (f, usadas)
