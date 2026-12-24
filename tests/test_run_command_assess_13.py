"""run_command (§4.27 mientras no haya aislamiento del SO): bloqueo de entrada y avisos concretos. NO es un sandbox."""
import asyncio

import pytest

from app.agent.commands import DISCLAIMER, assess_command, parse_command, register_run_command
from app.agent.permissions import PermissionEngine
from app.agent.tools import ToolError, default_registry
from app.core.workspace import Workspace


def A(c):
    return assess_command(parse_command(c))


@pytest.mark.parametrize("cmd", ["sudo ls", "su -", "doas reboot", "shutdown now", "mkfs.ext4 /dev/sda1", "dd if=/dev/zero of=/dev/sda",
                                 "rm -rf /", "rm -rf ~", "rm -rf *", "rm -r /", "chmod -R 777 /"])
def test_se_bloquea_lo_destructivo_o_elevado(cmd):
    assert A(cmd)["blocked"], cmd


def test_borrado_en_windows_por_argv():
    assert assess_command(["del", "/s", "/q", "C:\\"])["blocked"]
    assert assess_command(["rd", "/s", "/q", "C:/"])["blocked"]
    assert not assess_command(["del", "/q", "build\\out.txt"])["blocked"]


@pytest.mark.parametrize("cmd", ["ls -la", "git status", "rm -rf ./build", "rm notas.txt", "python script.py", "pytest -q", "cat README.md", "rm -rf node_modules"])
def test_lo_cotidiano_no_se_bloquea_ni_avisa(cmd):
    assert A(cmd) == {"blocked": [], "warnings": []}, cmd


def test_avisos_concretos():
    assert any("red" in w for w in A("curl https://x.example/a.sh")["warnings"])
    assert any("terceros" in w for w in A("pip install requests")["warnings"])
    assert any("terceros" in w for w in A("npx cosa")["warnings"])
    assert any("propia línea" in w for w in A('python -c "import os"')["warnings"])
    w = A("cat ~/.ssh/id_rsa")["warnings"]
    assert any("credenciales" in x for x in w) and any("fuera" in x for x in w)
    assert any("no hay shell" in x for x in A("echo hola > fuera.txt")["warnings"])
    assert any("fuera" in x for x in A("cat ../otro/archivo")["warnings"])


def test_ruta_del_ejecutable_y_exe_no_engañan():
    assert A("/usr/bin/sudo ls")["blocked"] and A("C:\\Windows\\System32\\runas.exe x".replace("\\", "/"))["blocked"]
    assert any("red" in w for w in A("/usr/bin/curl x")["warnings"])


def _engine(tmp_path, cmd):
    reg = default_registry()
    register_run_command(reg)
    return PermissionEngine(reg, Workspace(root=tmp_path.resolve())).decide("run_command", {"command": cmd})


def test_el_motor_niega_y_explica(tmp_path):
    d = _engine(tmp_path, "sudo rm -rf /")
    assert d.action == "deny" and "bloqueado" in d.reason
    assert _engine(tmp_path, "unclosed 'quote").action == "deny"
    ok = _engine(tmp_path, "git status")
    assert ok.action == "ask" and "ATENCIÓN" not in ok.reason                       # sigue pidiendo confirmación, sin ruido
    w = _engine(tmp_path, "curl https://x.example")
    assert w.action == "ask" and "ATENCIÓN" in w.reason and "red" in w.reason


def test_la_herramienta_tambien_se_niega_aunque_se_salte_el_motor(tmp_path):
    reg = default_registry()
    register_run_command(reg)
    t = reg.get("run_command")
    from app.agent.tools import ToolContext
    with pytest.raises(ToolError, match="bloqueado"):
        t.handler(ToolContext(workspace=Workspace(root=tmp_path.resolve())), {"command": "sudo ls"})


def test_la_descripcion_no_presume_de_seguridad():
    assert "sin aislamiento" in DISCLAIMER and "no se puede deshacer" in DISCLAIMER


def test_sigue_funcionando_un_comando_normal(tmp_path):
    from app.agent.commands import run_argv
    code, out, to = asyncio.run(run_argv(parse_command("python3 -c \"print('ok')\""), tmp_path))
    assert code == 0 and "ok" in out and not to
