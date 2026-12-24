"""P46: modo código — intermedios fuera del contexto, sin escritura expuesta, sin sockets ni ~/.ssh, límite de llamadas."""
import asyncio
import os

import pytest

from app.agent import codemode as cm

pytestmark = pytest.mark.skipif(os.name == "nt", reason="los límites POSIX se prueban en macOS/Linux")

TOOLS = [cm.ToolSpec("fs__read_file", "Lee un archivo", {"path": "string"}, read_only=True),
         cm.ToolSpec("web_search", "Busca", {"q": "string"}, read_only=True),
         cm.ToolSpec("fs__write_file", "Escribe", {"path": "string", "content": "string"}, read_only=False)]


async def resolver(nombre, args):
    if nombre == "fs__read_file":
        return "linea\n" * 5000 + f"FIN {args['path']}"
    return "resultado de " + args.get("q", "")


def run(script, **kw):
    return asyncio.run(cm.run(script, TOOLS, resolver, use_os_sandbox=False, **kw))


def test_escritura_no_se_expone():
    assert [t.name for t in cm.exposed(TOOLS)] == ["fs__read_file", "web_search"]
    assert "fs__write_file" not in cm.stubs(TOOLS)
    r = run("print(_call('fs__write_file', {'path': 'x', 'content': 'y'}))")
    assert not r.ok and "no disponible" in (r.output + r.error)


def test_intermedios_no_vuelven_al_contexto():
    r = run("total = sum(fs__read_file(path=f'a{i}').count('linea') for i in range(3))\nprint(total)")
    assert r.ok, r.error
    assert r.output.strip() == "15000" and r.calls == 3
    assert r.intermediate_chars > 90000 and len(r.output) < 20


def test_sin_sockets():
    r = run("import socket\nsocket.socket()")
    assert not r.ok and "socket" in r.error


def test_sin_leer_ssh_ni_fuera_del_tmp():
    r = run(f"open({os.path.expanduser('~/.ssh/id_rsa')!r}).read()")
    assert not r.ok and "temporal" in r.error
    r = run("open('/etc/passwd').read()")
    assert not r.ok


def test_puede_usar_su_tmp():
    r = run("open('x.txt','w').write('hola')\nprint(open('x.txt').read())")
    assert r.ok and r.output.strip() == "hola"


def test_sin_subprocesos_ni_entorno():
    assert not run("import subprocess\nsubprocess.run(['ls'])").ok
    r = run("print(sorted(k for k in os.environ if k not in ('HOME','TMPDIR','PYTHONIOENCODING','LANG','LC_ALL','LC_CTYPE','__CF_USER_TEXT_ENCODING')))")
    assert r.ok and r.output.strip() == "[]"


def test_limite_de_llamadas():
    r = run("for i in range(30):\n    try:\n        web_search(q=str(i))\n    except RuntimeError as e:\n        print('LIMITE', e); break",
            max_calls=20)
    assert "LIMITE" in r.output and r.calls == 21 and not r.ok


def test_tiempo_agotado():
    r = run("while True: pass", max_seconds=1.5)
    assert not r.ok and "tiempo" in r.error


def test_salida_con_tope():
    r = run("print('x' * 100000)")
    assert len(r.output) < cm.MAX_OUTPUT_TOKENS * 4 and "recortada" in r.output


def test_activacion_automatica():
    assert not cm.should_activate(False, "high", 5, 0)
    assert not cm.should_activate(True, "mid", 5, 0)
    assert cm.should_activate(True, "high", 3, 0) and cm.should_activate(True, "ultra", 1, 2500)
    assert not cm.should_activate(True, "high", 2, 100)
