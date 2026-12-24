"""22-dic, actividad de Andromeda Code: lo que el servidor cuenta de cada paso y los títulos que se guardaban cortados."""
import shutil

import pytest

from app.agent.loop_support import step_preview
from app.agent.task_intent import Intent, file_created
from app.chats.store import _full_title
from app.execution.tools import STEP_INFO, ToolContext, note_step


def test_la_salida_de_un_comando_llega_entera_o_con_principio_y_final():
    assert step_preview("run_command", "x" * 4000) == "x" * 4000
    largo = step_preview("run_command", "INICIO" + "x" * 9000 + "ERROR FINAL")
    assert largo.startswith("INICIO") and largo.endswith("ERROR FINAL") and "[…]" in largo and len(largo) < 4100
    assert len(step_preview("read_file", "x" * 9000)) == 300


def test_note_step_sin_paso_en_marcha_no_hace_nada():
    note_step(images=["a.png"])
    assert STEP_INFO.get() is None


@pytest.mark.skipif(not shutil.which("git"), reason="sin git")
def test_un_comando_dice_como_termino(tmp_path, monkeypatch):
    from app.core.workspace import Workspace
    from app.execution.commands import _handler_raw
    monkeypatch.setenv("ANDROMEDA_SANDBOX_ALLOW_PARTIAL", "1")
    info: dict = {}
    marca = STEP_INFO.set(info)
    try:
        _handler_raw(ToolContext(workspace=Workspace(root=tmp_path.resolve())), {"command": "git no-existe"})
    finally:
        STEP_INFO.reset(marca)
    assert info["exec"]["exit"] not in (0, None) and info["exec"]["timeout"] is False


def test_una_imagen_hecha_con_un_comando_cuenta_como_archivo_creado():
    pide = Intent(kind="create_file", extensions=("png",))
    paso = {"type": "tool", "name": "run_command", "ok": True, "args": {"command": "python3 foto.py"}}
    assert not file_created([paso], pide)
    assert file_created([{**paso, "images": ["foto.png"]}], pide)
    assert not file_created([{**paso, "ok": False, "images": ["foto.png"]}], pide)
    assert not file_created([{**paso, "name": "read_image", "images": ["foto.png"]}], pide)      # verla no es crearla


def test_los_titulos_cortados_se_recuperan_y_los_demas_no_se_tocan():
    largo = "Quiero que arregles el panel lateral derecho de Andromeda Code"
    assert _full_title(largo[:42] + "…", largo) == largo
    assert _full_title("Mi título…", largo) == "Mi título…"
    assert _full_title("Corto", largo) == "Corto"
    assert _full_title(None, largo) is None
    assert len(_full_title(("palabra " * 40)[:42] + "…", "palabra " * 40)) <= 120
