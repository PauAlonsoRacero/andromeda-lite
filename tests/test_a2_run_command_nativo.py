"""Lote A2: el run_command nativo (ANDROMEDA_ALLOW_SHELL=1) no pasa por un shell y reutiliza agent/commands.py."""
from __future__ import annotations

from pathlib import Path

import re

import pytest

from app.mcp.builtin_tools import call_builtin

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_ALLOW_SHELL", "1")
    return tmp_path


def test_no_hay_shell_en_el_codigo():
    src = (ROOT / "backend/app/execution/mcp_builtins.py").read_text(encoding="utf-8")
    assert "create_subprocess_shell" not in src
    assert re.search(r"(agent|execution)(\.commands| import commands)", src)


@pytest.mark.asyncio
async def test_python_c_con_os_system_se_rechaza(ws):
    r = await call_builtin("run_command", {"command": "python3 -c \"__import__('os').system('touch pwned')\""})
    assert r.is_error and not (ws / "pwned").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("cmd", ["echo hola\ntouch pwned", "echo hola\r\ntouch pwned"])
async def test_salto_de_linea_no_ejecuta_un_segundo_comando(ws, cmd):
    r = await call_builtin("run_command", {"command": cmd})
    assert r.is_error and not (ws / "pwned").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("cmd", ["echo hola & touch pwned", "echo hola || touch pwned", "cat < /etc/hosts",
                                 "echo a && touch pwned", "echo a; touch pwned", "echo $(touch pwned)", "echo `touch pwned`"])
async def test_operadores_de_shell_se_rechazan(ws, cmd):
    r = await call_builtin("run_command", {"command": cmd})
    assert r.is_error and not (ws / "pwned").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("cmd", ["find . -delete", "find . -name x -exec touch pwned ;", "find . -execdir touch pwned ;"])
async def test_find_delete_y_exec_se_rechazan(ws, cmd):
    (ws / "x").write_text("1")
    r = await call_builtin("run_command", {"command": cmd})
    assert r.is_error and (ws / "x").exists() and not (ws / "pwned").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("cmd", ["cat ~/.ssh/id_rsa", "cat /etc/passwd", "cat ../secreto", "head -n1 ../../x"])
async def test_lectura_de_claves_o_fuera_del_workspace_se_rechaza(ws, cmd):
    r = await call_builtin("run_command", {"command": cmd})
    assert r.is_error
    assert "root:x:0:0" not in (r.content[0]["text"] if r.content else "")


@pytest.mark.asyncio
async def test_pip_install_y_node_e_se_rechazan(ws):
    for cmd in ("pip install requests", "node -e \"require('fs').writeFileSync('pwned','1')\""):
        r = await call_builtin("run_command", {"command": cmd})
        assert r.is_error
    assert not (ws / "pwned").exists()


@pytest.mark.asyncio
async def test_lo_legitimo_sigue_funcionando(ws):
    (ws / "contar.py").write_text("print('n=1')\n")
    r = await call_builtin("run_command", {"command": "python3 contar.py"})
    assert not r.is_error and "n=1" in r.content[0]["text"]
    r = await call_builtin("run_command", {"command": "echo hola"})
    assert not r.is_error and "hola" in r.content[0]["text"]
    r = await call_builtin("run_command", {"command": "ls"})
    assert not r.is_error and "contar.py" in r.content[0]["text"]


@pytest.mark.asyncio
async def test_programa_fuera_de_la_lista_blanca_y_con_ruta(ws):
    for cmd in ("rm -rf /", "/bin/rm x", "touch pwned"):
        r = await call_builtin("run_command", {"command": cmd})
        assert r.is_error
    assert not (ws / "pwned").exists()


def test_assess_command_avisa_de_find_delete():
    from app.agent.commands import assess_command
    assert any("find" in w for w in assess_command(["find", ".", "-delete"])["warnings"])
    assert any("find" in w for w in assess_command(["find", ".", "-exec", "rm", "{}", ";"])["warnings"])
    assert not any("find" in w for w in assess_command(["find", ".", "-name", "x"])["warnings"])
