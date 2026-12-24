"""P33 · S25 (python -c), S27 (tope y envoltorio de resultados MCP), S28 (num_ctx en las llamadas con herramientas),
y que ninguna ruta pueda activar ANDROMEDA_ALLOW_SHELL."""
import inspect
import re
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def test_s28_opciones_del_ejecutor_llevan_num_ctx(monkeypatch):
    from app.core import inference_tuning as it
    from app.inference.load_profile import PROFILES
    from app.mcp import executor
    hw = SimpleNamespace(total_vram_gb=44.0, ram_total_gb=48.0, cpu_cores=16, acceleration="metal")
    monkeypatch.setattr(it, "_CURRENT_HARDWARE", hw)
    PROFILES.reset("modelo-inventado:1b")
    op = executor._opciones_modelo("modelo-inventado:1b", {"temperature": 0.3})
    assert op.get("num_ctx"), op
    src = inspect.getsource(executor)
    assert src.count("_opciones_modelo(model_name") >= 1 and "provider_for(model_name" in src   # P21: la otra llamada va por el proveedor (num_ctx incluido)
    assert '"options": {"temperature": 0.3, "num_predict": 4096}' not in src


def test_s27_resultado_largo_se_recorta_y_errores_se_envuelven():
    from app.mcp import executor
    src = inspect.getsource(executor.MCPExecutor)
    assert "RESULT_MAX_CHARS" in src and 'else "ERROR: " + wrap_external(' in src


def test_s25_run_command_rechaza_interpretes_en_linea(monkeypatch, tmp_path):
    """Sin diálogo de aprobación (herramienta integrada), el código en línea se rechaza; en el agente pide aprobación."""
    import asyncio

    from app.agent import commands
    from app.mcp import builtin_tools
    monkeypatch.setenv("ANDROMEDA_ALLOW_SHELL", "1")
    monkeypatch.setattr(builtin_tools, "_root", lambda: tmp_path)
    for cmd in ("python3 -c print(1)", "node -e 1", "python -c print(1)"):
        r = asyncio.run(builtin_tools.call_builtin("run_command", {"command": cmd}))
        assert r.is_error, cmd
        assert commands.assess_command(cmd.split())["warnings"]          # en el agente: aviso y aprobación humana


def test_ninguna_ruta_escribe_allow_shell():
    for p in (ROOT / "backend" / "app" / "routes").glob("*.py"):
        assert not re.search(r"environ\[[\"']ANDROMEDA_ALLOW_SHELL", p.read_text(encoding="utf-8")), p.name


def test_s30_borrar_skill_con_ruta_relativa_no_sale_de_su_carpeta(tmp_path):
    from app.skills.loader import SkillRegistry as SkillLoader
    datos = tmp_path / "datos"
    (datos / "importante").mkdir(parents=True)
    usr = tmp_path / "datos" / "skills"
    usr.mkdir()
    loader = SkillLoader.__new__(SkillLoader)
    loader.user_skills_dir = usr
    for sid in ("..", "../importante", "a/../..", "", "A"):
        assert loader.delete_user_skill(sid) is False
    assert (datos / "importante").is_dir()
