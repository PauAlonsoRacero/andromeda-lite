"""CORE-01 (Plan Maestro v10): un único resolvedor de datos, configuración y ejecutables (backend/app/platform_support/paths.py)."""
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from app.core import paths

RAIZ = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("plataforma,esperada", [
    ("darwin", "Library/Application Support/Andromeda"),
    ("linux", ".local/share/Andromeda"),
    ("win32", "AppData/Roaming/Andromeda"),
])
def test_carpeta_estandar_por_plataforma(tmp_path, plataforma, esperada):
    env = {"APPDATA": str(tmp_path / "AppData" / "Roaming")} if plataforma == "win32" else {}
    assert paths.platform_data_dir(home=tmp_path, platform=plataforma, environ=env) == tmp_path / esperada


def test_la_variable_manda(tmp_path):
    assert paths.data_dir(home=tmp_path, environ={"ANDROMEDA_DATA_DIR": str(tmp_path / "x")}) == tmp_path / "x"


def test_datos_antiguos_se_leen_en_su_sitio_sin_moverlos(tmp_path):
    antigua = tmp_path / ".andromeda"
    antigua.mkdir()
    for f in ("users.db", "mcp_secrets.json"):
        (antigua / f).write_text("x")
    (antigua / "backups").mkdir()
    (antigua / "backups" / "a.zip").write_text("zip")
    d = paths.data_dir(home=tmp_path, platform="linux", environ={})
    assert d == antigua                                                       # usuarios, secretos y copias siguen ahí
    assert (antigua / "users.db").exists() and (antigua / "backups" / "a.zip").exists()
    assert not (tmp_path / ".local" / "share" / "Andromeda").exists()          # no se creó ni movió nada


def test_la_estandar_con_datos_gana_a_la_antigua(tmp_path):
    (tmp_path / ".andromeda").mkdir()
    (tmp_path / ".andromeda" / "memory.db").write_text("x")
    est = tmp_path / ".local" / "share" / "Andromeda"
    est.mkdir(parents=True)
    (est / "memory.db").write_text("y")
    assert paths.data_dir(home=tmp_path, platform="linux", environ={}) == est


def test_carpeta_estandar_vacia_no_esconde_los_datos_antiguos(tmp_path):
    """La app de escritorio crea la estándar vacía al arrancar: eso no debe ocultar ~/.andromeda."""
    (tmp_path / ".andromeda").mkdir()
    (tmp_path / ".andromeda" / "ui_state.json").write_text("{}")
    (tmp_path / ".local" / "share" / "Andromeda").mkdir(parents=True)
    assert paths.data_dir(home=tmp_path, platform="linux", environ={}) == tmp_path / ".andromeda"


def test_config_path_no_sale_de_la_carpeta(tmp_path):
    env = {"ANDROMEDA_DATA_DIR": str(tmp_path)}
    assert paths.config_path("logs/diagnostics.jsonl", environ=env) == tmp_path / "logs" / "diagnostics.jsonl"
    for mala in ("../x", "/etc/passwd", ""):
        with pytest.raises(ValueError):
            paths.config_path(mala, environ=env)


def _modo(codigo: str, env: dict) -> str:
    out = subprocess.run([sys.executable, "-c", codigo], env=env, capture_output=True, text=True, cwd=str(RAIZ), check=True)
    return out.stdout.strip().splitlines()[-1]


@pytest.mark.parametrize("con_variable", [False, True])
def test_los_cuatro_modos_resuelven_la_misma_ruta(tmp_path, con_variable):
    """Servidor (config.Settings), CLI (cargado por archivo), escritorio (desktop._paths_module) y pruebas/desarrollo
    (app.core.paths) dan la misma carpeta, con y sin ANDROMEDA_DATA_DIR."""
    home = tmp_path / "home"
    (home / ".andromeda").mkdir(parents=True)
    (home / ".andromeda" / "memory.db").write_text("x")
    base = {k: v for k, v in os.environ.items() if not k.startswith(("ANDROMEDA_", "XDG_"))}
    base.update(HOME=str(home), USERPROFILE=str(home), PYTHONPATH=str(RAIZ / "backend"))
    if con_variable:
        base["ANDROMEDA_DATA_DIR"] = str(tmp_path / "datos")
    servidor = _modo("from app.config import Settings; from pathlib import Path; print(Path(Settings().memory_db_path).parent)", base)
    desarrollo = _modo("from app.core import paths; print(paths.data_dir())", base)
    cli = _modo("import sys; sys.path.insert(0, 'cli'); import andromeda_cli as c; print(c._data_dir())", base)
    spec = importlib.util.spec_from_file_location("andromeda_paths_t", RAIZ / "backend/app/platform_support/paths.py")
    assert spec is not None
    escritorio = _modo("import importlib.util as u; s=u.spec_from_file_location('p','backend/app/platform_support/paths.py'); m=u.module_from_spec(s);"
                       " s.loader.exec_module(m); print(m.data_dir())", base)
    esperado = str(tmp_path / "datos") if con_variable else str(home / ".andromeda")
    assert {servidor, desarrollo, cli, escritorio} == {esperado}


def test_desktop_usa_el_resolvedor():
    src = (RAIZ / "desktop.py").read_text(encoding="utf-8")
    assert "_paths_module().ensure_data_dir()" in src and '"Application Support"' not in src
    spec = (RAIZ / "build_desktop.spec").read_text(encoding="utf-8")
    assert '"platform_support" / "paths.py"' in spec


# Rutas literales prohibidas fuera del resolvedor: la carpeta de datos del usuario y la ruta relativa «data».
_PROHIBIDAS = [re.compile(r'expanduser\(\s*["\']~/\.andromeda'), re.compile(r'Path\.home\(\)\s*/\s*["\']\.andromeda["\']'),
               re.compile(r'["\']ANDROMEDA_DATA_DIR["\']\s*,\s*["\']data["\']'),
               re.compile(r'["\']ANDROMEDA_MEMORY_DB_PATH["\']\s*,\s*["\']data/'),
               re.compile(r'["\']Library["\']\s*/\s*["\']Application Support["\']\s*/\s*["\']Andromeda')]
_EXENTOS = {"backend/app/platform_support/paths.py"}


def test_sin_rutas_literales_fuera_del_modulo():
    malos = []
    for f in [*RAIZ.glob("backend/app/**/*.py"), RAIZ / "desktop.py", RAIZ / "cli" / "andromeda_cli.py"]:
        rel = f.relative_to(RAIZ).as_posix()
        if rel in _EXENTOS:
            continue
        for n, linea in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if any(p.search(linea) for p in _PROHIBIDAS):
                malos.append(f"{rel}:{n}: {linea.strip()[:100]}")
    assert malos == [], "\n".join(malos)


def test_una_sola_lista_de_carpetas_de_herramientas():
    """Las cinco búsquedas de ejecutables duplicadas (cli_runner, runtime_installer, protocol, diagnose, sandbox)
    delegan en paths.search_path/path_search."""
    for rel in ("backend/app/mcp/cli_runner.py", "backend/app/mcp/runtime_installer.py", "backend/app/mcp/protocol.py",
                "backend/app/routes/mcp.py"):
        src = (RAIZ / rel).read_text(encoding="utf-8")
        assert '"/opt/homebrew/bin"' not in src, rel


def test_path_search_ignora_atajos_de_la_store(tmp_path, monkeypatch):
    import shutil
    monkeypatch.setattr(shutil, "which", lambda n, path=None: r"C:\Users\x\AppData\Local\Microsoft\WindowsApps\python.exe")
    assert paths.path_search("python") is None


def test_con_datos_en_ambas_avisa_y_no_toca_la_antigua(tmp_path, caplog):
    for d in (tmp_path / ".andromeda", tmp_path / ".local" / "share" / "Andromeda"):
        d.mkdir(parents=True)
        (d / "memory.db").write_text("x")
    paths._avisado.clear()
    with caplog.at_level("WARNING", logger="andromeda.paths"):
        assert paths.data_dir(home=tmp_path, platform="linux", environ={}) == tmp_path / ".local" / "share" / "Andromeda"
    assert "carpeta antigua" in caplog.text and (tmp_path / ".andromeda" / "memory.db").exists()


def test_la_carpeta_estandar_de_datos_esta_protegida_en_el_sandbox():
    """Hallazgo de CORE-01: solo ~/.andromeda estaba en la lista sensible, pero la app de escritorio guarda el token en la
    carpeta estándar del sistema. Ahora las dos."""
    from app.core import sensitive_paths as sp
    for r in ("Library/Application Support/Andromeda", ".local/share/Andromeda", "AppData/Roaming/Andromeda", ".andromeda"):
        assert r in sp.SENSITIVE_HOME
