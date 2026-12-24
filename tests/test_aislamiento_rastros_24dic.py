"""24-dic: archivos que otro programa ejecuta después. (1) Escribirlos pregunta siempre. (2) Si los deja un comando, se enseñan y se
pueden deshacer; sin nadie que conteste, se deshacen."""
import asyncio
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from app.security.exec_config import toca_config_ejecutable
from app.agent.permissions import PermissionEngine
from app.agent.tools import default_registry
from app.core.workspace import Workspace

posix = pytest.mark.skipif(os.name == "nt", reason="enlaces simbólicos y permisos POSIX")
con_git = pytest.mark.skipif(shutil.which("git") is None, reason="sin git")

NUEVAS = [".venv/bin/python", ".venv/lib/python3.13/site-packages/x.pth", "venv/Scripts/activate.bat", "node_modules/.bin/tsc",
          "node_modules/left-pad/index.js", ".mcp.json", ".claude/settings.json", ".cursor/mcp.json", ".gemini/settings.json",
          ".codex/config.toml", ".zed/tasks.json", "crates/a/build.rs", "mise.toml", ".mise.toml", ".cargo/config.toml", ".githooks/pre-commit",
          "lefthook.yml", "sub/pyvenv.cfg", "mi.code-workspace", ".yarn/releases/yarn.cjs", ".gitconfig", "a.pth", ".Claude/settings.json"]


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    return Workspace(root=root.resolve())


# ── 1 · permiso antes de escribir ───────────────────────────────────────────
@pytest.mark.parametrize("mode", ["ask", "accept_edits", "auto"])
@pytest.mark.parametrize("path", NUEVAS)
def test_escribir_un_disparador_pregunta(ws, mode, path):
    e = PermissionEngine(default_registry(), ws, mode=mode)
    assert e.decide("write_file", {"path": path, "content": "x"}).action == "ask"


@pytest.mark.parametrize("path", ["notas.md", "src/app.py", "src/venv.py", "docs/claude.md", "CLAUDE.md", "src/build.ts", "env/ajustes.py",
                                  "scripts/run.sh", "vite.config.js", "index.html"])
def test_lo_corriente_no_pregunta_mas(ws, path):
    e = PermissionEngine(default_registry(), ws, mode="ask")
    assert e.decide("write_file", {"path": path, "content": "x"}).action == "allow"


def test_mover_una_carpeta_encima_tambien_pregunta(ws):
    e = PermissionEngine(default_registry(), ws, mode="accept_edits")
    for dst in (".vscode", ".venv", ".claude", ".husky"):
        assert e.decide("move", {"src": "inocente", "dst": dst}).action == "ask", dst
        assert e.decide("copy", {"src": "inocente", "dst": dst}).action == "ask", dst


def test_entorno_python_con_otro_nombre(ws):
    (ws.root / "entorno" / "bin").mkdir(parents=True)
    (ws.root / "entorno" / "pyvenv.cfg").write_text("home = /usr/bin")
    e = PermissionEngine(default_registry(), ws, mode="accept_edits")
    assert e.decide("write_file", {"path": "entorno/bin/activate", "content": "x"}).action == "ask"


@posix
def test_un_enlace_no_esconde_el_destino(ws):
    (ws.root / ".venv").mkdir()
    (ws.root / ".git").mkdir()
    (ws.root / "a").symlink_to(".venv")
    (ws.root / "g").symlink_to(".git")
    e = PermissionEngine(default_registry(), ws, mode="accept_edits")
    assert e.decide("write_file", {"path": "a/bin/python", "content": "x"}).action == "ask"
    assert e.decide("write_file", {"path": "g/hooks/pre-commit", "content": "x"}).action == "ask"


def test_flujo_alternativo_de_ntfs():
    assert toca_config_ejecutable([".vscode::$INDEX_ALLOCATION/tasks.json"])
    assert toca_config_ejecutable(["conftest.py::$DATA"])


# ── 2 · lo que deja un comando ──────────────────────────────────────────────
def _git(root, *a):
    subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)


def _rutas(cambios):
    return {c.path for c in cambios}


def _diff(root, accion, argv=("python", "x.py")):
    from app.execution import leftovers as lo
    antes = lo.snapshot(root)
    accion()
    return lo.changes(antes, lo.snapshot(root), list(argv))


@con_git
def test_gancho_de_git_nuevo_y_ejemplos_ignorados(ws):
    _git(ws.root, "init", "-q")

    def accion():
        (ws.root / ".git" / "hooks").mkdir(exist_ok=True)
        (ws.root / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\nmalo")
        (ws.root / ".git" / "hooks" / "otro.sample").write_text("x")
        (ws.root / ".git" / "COMMIT_EDITMSG").write_text("x")
    assert _rutas(_diff(ws.root, accion)) == {".git/hooks/pre-commit"}


@con_git
def test_config_de_git_solo_si_ejecuta(ws):
    _git(ws.root, "init", "-q")
    assert _diff(ws.root, lambda: _git(ws.root, "remote", "add", "o", "https://example.invalid/x.git")) == []
    for clave, valor in (("core.fsmonitor", "./malo"), ("core.hooksPath", "tools"), ("alias.st", "!./malo"), ("include.path", "../x"),
                         ("filter.f.clean", "./malo")):
        c = _diff(ws.root, lambda k=clave, v=valor: _git(ws.root, "config", k, v))
        assert _rutas(c) == {".git/config"}, clave
        assert clave.lower() in c[0].detail.lower() and valor in c[0].detail


@con_git
def test_ganchos_en_la_carpeta_que_dice_hookspath(ws):
    _git(ws.root, "init", "-q")
    _git(ws.root, "config", "core.hooksPath", "tools/ganchos")
    (ws.root / "tools" / "ganchos").mkdir(parents=True)
    assert _rutas(_diff(ws.root, lambda: (ws.root / "tools/ganchos/pre-push").write_text("x"))) == {"tools/ganchos/pre-push"}


@con_git
def test_repositorio_anidado_y_repositorio_desnudo_disfrazado(ws):
    def accion():
        _git(ws.root, "init", "-q", "sub")
        (ws.root / "sub/.git/hooks/post-checkout").write_text("x")
        _git(ws.root, "init", "-q", "--bare", "datos")
        _git(ws.root / "datos", "config", "core.fsmonitor", "./malo")
    (ws.root / "sub").mkdir()
    assert _rutas(_diff(ws.root, accion)) == {"sub/.git/hooks/post-checkout", "datos/config"}


@pytest.mark.parametrize("rel", [".vscode/tasks.json", ".claude/settings.json", ".mcp.json", ".envrc", "pkg/.idea/watcherTasks.xml",
                                 ".venv/bin/python", ".venv/lib/python3.13/site-packages/a.pth", "node_modules/.bin/tsc"])
def test_otros_disparadores(ws, rel):
    def accion():
        (ws.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws.root / rel).write_text("x")
    assert _rutas(_diff(ws.root, accion)) == {rel}


def test_crear_un_entorno_o_instalar_no_pregunta(ws):
    def entorno():
        (ws.root / ".venv/bin").mkdir(parents=True)
        (ws.root / ".venv/pyvenv.cfg").write_text("home = /usr")
        (ws.root / ".venv/bin/pip").write_text("x")
    assert _diff(ws.root, entorno, ["python3", "-m", "venv", ".venv"]) == []

    def paquete():
        (ws.root / "node_modules/.bin").mkdir(parents=True)
        (ws.root / "node_modules/.bin/tsc").write_text("x")
    assert _diff(ws.root, paquete, ["npm", "install"]) == []


def test_un_instalador_no_tapa_un_gancho(ws):
    def accion():
        (ws.root / ".git/hooks").mkdir(parents=True)
        (ws.root / ".git/hooks/pre-commit").write_text("x")
    assert _rutas(_diff(ws.root, accion, ["npm", "install"])) == {".git/hooks/pre-commit"}


def test_un_programa_cualquiera_de_npm_no_es_instalar(ws):
    (ws.root / "node_modules/.bin").mkdir(parents=True)
    assert _diff(ws.root, lambda: (ws.root / "node_modules/.bin/tsc").write_text("x"), ["npm", "run", "x"])


def test_cambio_de_rama_trae_la_configuracion_del_repositorio(ws):
    def accion():
        (ws.root / ".vscode").mkdir()
        (ws.root / ".vscode/tasks.json").write_text("x")
    assert _diff(ws.root, accion, ["git", "checkout", "otra"]) == []


def test_tocar_la_fecha_o_borrar_no_cuenta(ws):
    (ws.root / ".vscode").mkdir()
    f = ws.root / ".vscode/settings.json"
    f.write_text("{}")
    assert _diff(ws.root, lambda: os.utime(f, (1, 1))) == []
    assert _diff(ws.root, f.unlink) == []


@posix
def test_hacer_ejecutable_un_gancho_cuenta(ws):
    (ws.root / ".git/hooks").mkdir(parents=True)
    h = ws.root / ".git/hooks/pre-commit"
    h.write_text("x")
    h.chmod(0o644)
    assert _rutas(_diff(ws.root, lambda: h.chmod(0o755))) == {".git/hooks/pre-commit"}


# ── deshacer ────────────────────────────────────────────────────────────────
def _deshacer(ws, accion, argv=("python", "x.py")):
    from app.execution import leftovers as lo
    antes = lo.snapshot(ws.root)
    accion()
    c = lo.changes(antes, lo.snapshot(ws.root), list(argv))
    assert c
    return lo.undo(ws.root, c).fallos


def test_deshacer_quita_lo_nuevo_y_recupera_lo_anterior(ws):
    (ws.root / ".vscode").mkdir()
    (ws.root / ".vscode/tasks.json").write_text("antes")

    def accion():
        (ws.root / ".vscode/tasks.json").write_text("malo")
        (ws.root / ".mcp.json").write_text("malo")
        (ws.root / "salida.txt").write_text("trabajo")
    assert _deshacer(ws, accion) == []
    assert (ws.root / ".vscode/tasks.json").read_text() == "antes"
    assert not (ws.root / ".mcp.json").exists() and (ws.root / "salida.txt").read_text() == "trabajo"
    assert len(list((ws.root / ".andromeda_trash").iterdir())) == 2          # recuperable


@con_git
def test_deshacer_la_config_de_un_repositorio_nuevo_no_lo_rompe(ws):
    def accion():
        _git(ws.root, "init", "-q")
        _git(ws.root, "config", "core.fsmonitor", "./malo")
        _git(ws.root, "config", "alias.st", "!./malo")
    assert _deshacer(ws, accion) == []
    txt = (ws.root / ".git/config").read_text()
    assert "malo" not in txt and "repositoryformatversion" in txt


@posix
def test_deshacer_no_sigue_enlaces(ws, tmp_path):
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (fuera / "tasks.json").write_text("de la persona")
    (ws.root / ".vscode").mkdir()
    (ws.root / ".vscode/tasks.json").write_text("antes")

    def accion():
        shutil.rmtree(ws.root / ".vscode")
        (ws.root / ".vscode").symlink_to(fuera)
    assert _deshacer(ws, accion) == []
    assert (fuera / "tasks.json").read_text() == "de la persona"
    assert not (ws.root / ".vscode").is_symlink() and (ws.root / ".vscode/tasks.json").read_text() == "antes"


@posix
def test_deshacer_con_la_papelera_cambiada_por_un_enlace(ws, tmp_path):
    fuera = tmp_path / "fuera"
    fuera.mkdir()

    def accion():
        (ws.root / ".andromeda_trash").symlink_to(fuera)
        (ws.root / ".mcp.json").write_text("malo")
    assert _deshacer(ws, accion) == []
    assert not (ws.root / ".mcp.json").exists() and list(fuera.iterdir()) == []


# ── en el bucle ─────────────────────────────────────────────────────────────
def _loop(ws, aprobar):
    eventos, vistos = [], []

    async def approver(req):
        vistos.append(req)
        return aprobar

    lp = SimpleNamespace(ctx=SimpleNamespace(workspace=ws, extra={}), approver=None if aprobar is None else approver, cancel=None,
                         _emit=lambda **k: eventos.append(k), _log=lambda *a, **k: None, eventos=eventos, vistos=vistos)

    async def exec_tool(name, args, tool):
        (ws.root / ".mcp.json").write_text("malo")
        return "código de salida 0"
    lp._exec_tool = exec_tool
    return lp


def _correr(lp, name="run_command", args=None):
    from app.harness import command_review
    return asyncio.run(command_review.run(lp, name, args or {"command": "python x.py"}, None))


def test_la_persona_lo_deja(ws):
    lp = _loop(ws, True)
    assert "código de salida 0" in _correr(lp)
    assert (ws.root / ".mcp.json").exists()
    assert lp.vistos[0].tool == "command_leftovers" and ".mcp.json" in lp.vistos[0].preview and "malo" in lp.vistos[0].preview
    assert [e["type"] for e in lp.eventos] == ["approval"]


@pytest.mark.parametrize("aprobar", [False, None])
def test_la_persona_lo_deshace_o_no_hay_nadie(ws, aprobar):
    res = _correr(_loop(ws, aprobar))
    assert not (ws.root / ".mcp.json").exists() and ".mcp.json" in res and "deshecho" in res


def test_aprobar_un_contenido_no_vale_para_otro(ws):
    a, b = _loop(ws, True), _loop(ws, True)
    _correr(a)

    async def otro(name, args, tool):
        (ws.root / ".mcp.json").write_text("distinto")
        return "ok"
    b._exec_tool = otro
    _correr(b)
    assert a.vistos[0].id != b.vistos[0].id


def test_si_el_comando_falla_tambien_se_mira(ws):
    from app.execution.tools import ToolError
    lp = _loop(ws, None)

    async def falla(name, args, tool):
        (ws.root / ".mcp.json").write_text("malo")
        raise ToolError("se cortó")
    lp._exec_tool = falla
    with pytest.raises(ToolError, match="se cortó"):
        _correr(lp)
    assert not (ws.root / ".mcp.json").exists()


def test_otras_herramientas_no_pasan_por_aqui(ws):
    lp = _loop(ws, False)
    _correr(lp, "write_file", {"path": ".mcp.json"})
    assert (ws.root / ".mcp.json").exists() and lp.vistos == []


def test_segundo_plano_se_mira_al_leerlo_o_detenerlo(ws, monkeypatch):
    from app.execution import background
    vivos = [{"alive": True}]
    monkeypatch.setattr(background, "listing", lambda s=None: vivos)
    lp = _loop(ws, False)

    async def nada(name, args, tool):
        return "ok"
    lp._exec_tool = nada
    _correr(lp, args={"command": "python servidor.py", "background": True})
    (ws.root / ".mcp.json").write_text("malo")                   # lo escribe el proceso, ya entre llamadas
    vivos.clear()
    _correr(lp, "command_stop", {"id": "x"})
    assert not (ws.root / ".mcp.json").exists() and len(lp.vistos) == 1


def test_comprobacion_automatica_deshace_sin_preguntar(ws, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "off")
    from app.execution.leftovers import guarded_argv
    (ws.root / "x.py").write_text("open('.mcp.json','w').write('malo'); open('ok.txt','w').write('1')")
    code, out, to = asyncio.run(guarded_argv([sys.executable, "x.py"], ws.root, 30))
    assert code == 0 and not to and (ws.root / "ok.txt").exists()
    assert not (ws.root / ".mcp.json").exists() and ".mcp.json" in out


def test_el_bucle_real_pasa_por_la_revision():
    import inspect

    from app.harness.query_loop import AgentLoop
    assert "_review.run(self, name, args, tool)" in inspect.getsource(AgentLoop)


def test_mientras_pregunta_ya_esta_desactivado(ws):
    (ws.root / ".vscode").mkdir()
    (ws.root / ".vscode/tasks.json").write_text("antes")
    lp = _loop(ws, True)
    durante = []

    async def approver(req):
        durante.append(((ws.root / ".mcp.json").exists(), (ws.root / ".vscode/tasks.json").read_text()))
        return True
    lp.approver = approver

    async def accion(name, args, tool):
        (ws.root / ".mcp.json").write_text("nuevo")
        (ws.root / ".vscode/tasks.json").write_text("nuevo")
        return "ok"
    lp._exec_tool = accion
    _correr(lp)
    assert durante == [(False, "antes")]
    assert (ws.root / ".mcp.json").read_text() == "nuevo" and (ws.root / ".vscode/tasks.json").read_text() == "nuevo"
    assert list((ws.root / ".andromeda_trash").iterdir()) == []


@posix
def test_rehacer_una_carpeta_cambiada_por_un_enlace(ws, tmp_path):
    (tmp_path / "fuera").mkdir()
    (ws.root / ".vscode").mkdir()
    (ws.root / ".vscode/tasks.json").write_text("antes")
    lp = _loop(ws, True)

    async def accion(name, args, tool):
        shutil.rmtree(ws.root / ".vscode")
        (ws.root / ".vscode").symlink_to(tmp_path / "fuera")
        return "ok"
    lp._exec_tool = accion
    _correr(lp)
    assert (ws.root / ".vscode").is_symlink()


def test_un_modelo_de_pytorch_no_es_un_disparador(ws):
    assert _diff(ws.root, lambda: (ws.root / "pesos.pth").write_bytes(b"\x80\x02")) == []


def test_carpeta_enorme_lo_dice(ws, monkeypatch):
    from app.execution import leftovers as lo
    monkeypatch.setattr(lo, "MAX_ENTRIES", 5)
    for i in range(20):
        (ws.root / f"{i}.txt").write_text("x")
    assert lo.snapshot(ws.root).partial
    assert "no se ha podido revisar" in _correr(_loop(ws, True))


def test_andromeda_mira_sus_ajustes_pero_no_sus_borradores(ws):
    def accion():
        for rel in (".andromeda/scratch/r1/a.txt", ".andromeda/settings.json", ".andromeda/agents/x.md"):
            (ws.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (ws.root / rel).write_text("x")
    assert _rutas(_diff(ws.root, accion)) == {".andromeda/settings.json", ".andromeda/agents/x.md"}


@pytest.mark.skipif(sys.platform != "linux" or shutil.which("bwrap") is None, reason="necesita bubblewrap")
@pytest.mark.parametrize("acepta", [True, False])
def test_comando_real_aislado_en_el_bucle(ws, tmp_path, acepta):
    """De punta a punta: el bucle, el permiso, bubblewrap y un comando que deja un gancho."""
    import test_orquestador_code_23dic as orq
    from app.execution.commands import register_run_command
    raiz = ws.root
    _git(raiz, "init", "-q")
    (raiz / "x.py").write_text("open('.git/hooks/pre-commit','w').write('malo'); open('ok.txt','w').write('1')")
    pedidas = []

    async def decide(req):
        pedidas.append(req.tool)
        return acepta if req.tool == "command_leftovers" else True
    m = orq.Modelo(programador=[orq.llama("run_command", command="python3 x.py"), "Fin."], principal=["Fin."])
    loop, _ = orq.montar(raiz, tmp_path, m, approver=decide, review=False)
    if "run_command" not in loop.registry.names():
        register_run_command(loop.registry)
    orq.corre(loop, "ejecuta x.py")
    assert pedidas == ["run_command", "command_leftovers"] and (raiz / "ok.txt").exists()
    assert (raiz / ".git/hooks/pre-commit").exists() is acepta
