"""SEC-04 (Plan Maestro v10, G-013): una sola lista de rutas sensibles, completa, que consumen todos los aislamientos."""
import os
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
NUEVAS = (".mcp-auth", ".claude", ".claude.json", ".codex", ".gemini", ".cursor", ".copilot", ".config/github-copilot",
          ".pgpass", ".my.cnf", ".config/rclone", ".local/share/keyrings")


def test_la_lista_es_unica_y_la_comparten_los_consumidores():
    from app.agent import sandbox
    from app.code import folders
    from app.core import sensitive_paths as sp
    assert sandbox.SENSITIVE_HOME is sp.SENSITIVE_HOME and sandbox.SENSITIVE_HOME_WRITE is sp.SENSITIVE_HOME_WRITE
    assert {".ssh", ".mcp-auth", ".claude"} <= set(folders._SECRET_PARTS)
    definiciones = [p for p in (RAIZ / "backend" / "app").rglob("*.py") if "SENSITIVE_HOME = (" in p.read_text(encoding="utf-8")]
    assert [p.name for p in definiciones] == ["sensitive_paths.py"]


@pytest.mark.parametrize("ruta", NUEVAS)
def test_cubre_agentes_de_ia_bases_de_datos_y_llaveros(ruta):
    from app.core import sensitive_paths as sp
    assert ruta in sp.SENSITIVE_HOME


def test_los_perfiles_de_aislamiento_niegan_las_rutas_nuevas(tmp_path):
    from app.agent import sandbox
    from app.mcp import cli_runner
    perfil = sandbox.seatbelt_profile(tmp_path, home="/Users/prueba")
    cli = cli_runner.seatbelt_profile(tmp_path, {}, home="/Users/prueba")
    for r in (".mcp-auth", ".claude", ".pgpass"):
        linea = f'(deny file-read* file-write* (subpath "/Users/prueba/{r}"))'
        assert linea in perfil and linea in cli, r


def test_is_sensitive_directo_dentro_y_falso_positivo(tmp_path):
    from app.core import sensitive_paths as sp
    casa = tmp_path / "casa"
    (casa / ".ssh").mkdir(parents=True)
    (casa / "Documentos" / "proyecto").mkdir(parents=True)
    assert sp.is_sensitive(casa / ".ssh" / "id_ed25519", home=casa)
    assert sp.is_sensitive(casa / ".mcp-auth", home=casa)
    assert sp.is_sensitive(casa / ".claude.json", home=casa)
    assert not sp.is_sensitive(casa / "Documentos" / "proyecto" / "notas.md", home=casa)
    assert not sp.is_sensitive(casa / ".sshx", home=casa)                    # prefijo de nombre, no de ruta
    assert not sp.is_sensitive("/otro/sitio/.ssh/x", home=casa)              # fuera de la carpeta personal


@pytest.mark.skipif(os.name == "nt", reason="crear enlaces simbólicos en Windows exige privilegios")
def test_is_sensitive_sigue_enlaces_simbolicos(tmp_path):
    from app.core import sensitive_paths as sp
    casa = tmp_path / "casa"
    (casa / ".aws").mkdir(parents=True)
    (casa / ".aws" / "credentials").write_text("x", encoding="utf-8")
    (casa / "proyecto").mkdir()
    (casa / "proyecto" / "inocente.txt").symlink_to(casa / ".aws" / "credentials")
    (casa / "atajo").symlink_to(casa / ".aws")
    assert sp.is_sensitive(casa / "proyecto" / "inocente.txt", home=casa)
    assert sp.is_sensitive(casa / "atajo" / "credentials", home=casa)


def test_is_sensitive_ignora_mayusculas_donde_el_disco_las_ignora(tmp_path):
    from app.core import sensitive_paths as sp
    casa = tmp_path / "casa"
    casa.mkdir()
    assert sp.is_sensitive(str(casa / ".SSH" / "id_rsa"), home=casa, case_insensitive=True)       # macOS y Windows
    assert not sp.is_sensitive(str(casa / ".SSH" / "id_rsa"), home=casa, case_insensitive=False)  # Linux: es otra carpeta
    assert sp.is_sensitive(str(casa) + "\\AppData\\Roaming\\gcloud\\x", home=casa, case_insensitive=True)


# ── Consumidores por texto: el filtro de comandos del agente y el guardián (SEC-04, segunda parte)
@pytest.mark.parametrize("arg", ["~/.mcp-auth/mcp-remote-0.1/tokens.json", "/home/u/.pgpass", "~/.my.cnf", "~/.claude.json",
                                 "$HOME/.codex/auth.json", "~/.config/rclone/rclone.conf", "~/.local/share/keyrings/login.keyring",
                                 "~/.ssh/id_ed25519", "C:\\Users\\u\\AppData\\Roaming\\gcloud\\credentials.db"])
def test_el_filtro_de_comandos_avisa_de_las_rutas_nuevas(arg):
    from app.agent import commands
    assert "toca un archivo que suele guardar credenciales o claves" in commands.assess_command(["cat", arg])["warnings"], arg


@pytest.mark.parametrize("arg", ["./.claude/settings.json", ".codex/notas.md", "docs/.gemini/plantilla.md", "src/my.cnf.example"])
def test_las_carpetas_de_asistentes_dentro_del_proyecto_no_son_secretos(arg):
    from app.agent import commands
    assert "toca un archivo que suele guardar credenciales o claves" not in commands.assess_command(["cat", arg])["warnings"], arg


def test_el_guardian_niega_leer_las_rutas_nuevas_y_no_las_del_proyecto():
    from app.core import guard
    for arg in ("~/.mcp-auth/x/tokens.json", "~/.pgpass", "$HOME/.claude/.credentials.json", "~/.my.cnf"):
        assert guard.evaluate([], "run_command", {"argv": ["cat", arg]}, risk="exec").decision == "deny", arg
    assert guard.evaluate([], "run_command", {"argv": ["cat", ".claude/settings.json"]}, risk="exec").decision == "allow"


def test_las_expresiones_salen_de_la_lista_unica():
    from app.core import sensitive_paths as sp
    import inspect
    from app.agent import commands
    from app.core import guard
    assert "sensitive_paths" in inspect.getsource(commands) and "sensitive_paths" in inspect.getsource(guard)
    for nombre in (".mcp-auth", ".pgpass", ".claude.json"):
        assert nombre in sp.SECRET_FILE_NAMES or nombre in sp.HOME_ONLY_NAMES


def test_la_puerta_del_workspace_niega_rutas_sensibles_aunque_el_workspace_las_contenga(tmp_path, monkeypatch):
    """Defensa final: si la raíz de trabajo llegara a ser la carpeta personal (variable de entorno, versión antigua),
    ni el visor ni el agente leen ~/.ssh."""
    from app.core import workspace as ws
    casa = tmp_path / "casa"
    (casa / ".ssh").mkdir(parents=True)
    (casa / ".ssh" / "id_test").write_text("CANARIO", encoding="utf-8")
    (casa / "notas.md").write_text("ok", encoding="utf-8")
    monkeypatch.setattr(ws.Path, "home", classmethod(lambda cls: casa))
    assert ws._resolve_inside(casa, "notas.md") == (casa / "notas.md").resolve()
    with pytest.raises(ws.WorkspaceError):
        ws._resolve_inside(casa, ".ssh/id_test")


def test_los_proyectos_dentro_de_la_carpeta_de_datos_siguen_funcionando(tmp_path, monkeypatch):
    """Regresión: los archivos de un proyecto viven en ~/.andromeda/projects/<id>/files (zona sensible)."""
    from app.core import workspace as ws
    casa = tmp_path / "casa"
    raiz = casa / ".andromeda" / "projects" / "p1" / "files"
    raiz.mkdir(parents=True)
    (raiz / "a.md").write_text("ok", encoding="utf-8")
    monkeypatch.setattr(ws.Path, "home", classmethod(lambda cls: casa))
    assert ws._resolve_inside(raiz, "a.md") == (raiz / "a.md").resolve()
    assert ws._resolve_inside(raiz, "nuevo/b.md") == (raiz / "nuevo" / "b.md").resolve()
