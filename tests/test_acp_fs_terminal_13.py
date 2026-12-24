"""ACP con archivos y terminal del editor: /read, /apply, /run y contexto de recursos. Editor simulado por stdio en memoria."""
import importlib.util
import io
import json
import os
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("andromeda_cli_acp2", ROOT / "cli" / "andromeda_cli.py")
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)

UNIDAD = "C:" if os.name == "nt" else ""          # en Windows una ruta absoluta lleva unidad
CWD = UNIDAD + "/proj"
URI = f"file:///{UNIDAD}/" if UNIDAD else "file:///"


def _posix(params):
    """Las rutas que recibe el editor, sin unidad y con «/», para compararlas igual en todos los sistemas."""
    return {k: v.replace("\\", "/").removeprefix(UNIDAD) if k in ("path", "cwd") and isinstance(v, str) else v for k, v in params.items()}


class Editor:
    """Responde a las peticiones del agente. `files` = búfer del editor (incluye lo no guardado)."""

    def __init__(self, files=None, allow=True, exit_code=0, output="ok\n"):
        self.files, self.allow, self.exit_code, self.output = dict(files or {}), allow, exit_code, output
        self.calls, self.updates = [], []
        self.ag = None

    def attach(self, ag):
        self.ag = ag
        orig = ag.send

        def send(obj):
            orig(obj)
            if "method" in obj and "id" in obj:
                threading.Thread(target=self._answer, args=(obj,), daemon=True).start()
            elif obj.get("method") == "session/update":
                self.updates.append(obj["params"]["update"])
        ag.send = send

    def _answer(self, req):
        m, p = req["method"], _posix(req["params"])
        self.calls.append((m, p))
        res = {}
        if m == "fs/read_text_file":
            if p["path"] not in self.files:
                return self.ag.handle({"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32002, "message": "no existe"}})
            res = {"content": self.files[p["path"]]}
        elif m == "fs/write_text_file":
            self.files[p["path"]] = p["content"]
        elif m == "session/request_permission":
            res = {"outcome": {"outcome": "selected", "optionId": "allow" if self.allow else "reject"}}
        elif m == "terminal/create":
            res = {"terminalId": "t1"}
        elif m == "terminal/output":
            res = {"output": self.output, "truncated": False, "exitStatus": {"exitCode": self.exit_code}}
        self.ag.handle({"jsonrpc": "2.0", "id": req["id"], "result": res})

    def tools(self):
        return [c[0] for c in self.calls]


def montar(caps=None, files=None, post=None, **kw):
    out = io.StringIO()
    ag = cli.AcpAgent("http://b", out=out, stream=lambda u, p, t, c, e: (t("respuesta con código:\n```py\nprint(1)\n```\n", None), c({})),
                      post=post or (lambda url, data, timeout=10: {"blocked": [], "warnings": []}))
    ed = Editor(files, **kw)
    ed.attach(ag)
    ag.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": caps if caps is not None else
              {"fs": {"readTextFile": True, "writeTextFile": True}, "terminal": True}}})
    ag.handle({"jsonrpc": "2.0", "id": 1, "method": "session/new", "params": {"cwd": CWD, "mcpServers": []}})
    sid = next(json.loads(x) for x in out.getvalue().splitlines() if '"sessionId"' in x and '"result"' in x)["result"]["sessionId"]
    return ag, ed, out, sid


def prompt(ag, out, sid, texto, mid=10, blocks=None):
    n = len(out.getvalue().splitlines())
    ag.handle({"jsonrpc": "2.0", "id": mid, "method": "session/prompt", "params": {"sessionId": sid, "prompt": blocks or [{"type": "text", "text": texto}]}})
    for t in ag.threads:
        t.join(10)
    msgs = [json.loads(x) for x in out.getvalue().splitlines()[n:]]
    return msgs


def texto(ed):
    return "".join(u["content"]["text"] for u in ed.updates if u.get("sessionUpdate") == "agent_message_chunk")


def test_anuncia_solo_los_comandos_que_el_editor_soporta():
    ag, ed, out, sid = montar()
    cmds = [u for u in ed.updates if u["sessionUpdate"] == "available_commands_update"]
    assert {c["name"] for c in cmds[0]["availableCommands"]} == {"read", "apply", "run"}
    ag2, ed2, out2, _ = montar(caps={"fs": {"readTextFile": True}})
    assert not [u for u in ed2.updates if u["sessionUpdate"] == "available_commands_update" and len(u["availableCommands"]) > 1]
    ag3, ed3, _o, _s = montar(caps={})
    assert not [u for u in ed3.updates if u["sessionUpdate"] == "available_commands_update"]


def test_read_lee_el_buffer_del_editor_y_lo_pone_en_el_contexto():
    ag, ed, out, sid = montar(files={"/proj/a.py": "x = 1  # sin guardar\n"})
    prompt(ag, out, sid, "/read a.py")
    assert ("fs/read_text_file", {"sessionId": sid, "path": "/proj/a.py"}) in ed.calls and "Añadido" in texto(ed)
    assert "x = 1  # sin guardar" in ag.sessions[sid]["history"][0]["content"]


@pytest.mark.parametrize("ref", ["../etc/passwd", "/etc/passwd", ".env", "sub/id_rsa", ".ssh/config", "/proj/../x", "file://otro-host/proj/a.py", "key.pem"])
def test_read_rechaza_fuera_del_proyecto_y_secretos(ref):
    ag, ed, out, sid = montar(files={"/proj/.env": "S=1", "/etc/passwd": "root", "/proj/key.pem": "K"})
    prompt(ag, out, sid, f"/read {ref}")
    assert not any(c[0] == "fs/read_text_file" for c in ed.calls) and "No puedo leer" in texto(ed)


def test_resource_link_y_embebido_van_al_prompt():
    vistos = []
    ag, ed, out, sid = montar(files={"/proj/a.py": "def f(): pass"})
    ag.stream = lambda u, p, t, c, e: (vistos.append(p), c({}))
    prompt(ag, out, sid, "", blocks=[{"type": "text", "text": "explica"}, {"type": "resource_link", "uri": URI + "proj/a.py", "name": "a.py"},
                                     {"type": "resource", "resource": {"uri": URI + "proj/b.py", "text": "BBB"}},
                                     {"type": "resource_link", "uri": URI + "proj/.env", "name": ".env"}])
    p = vistos[0]["prompt"]
    assert "def f(): pass" in p and "BBB" in p and "S=1" not in p and "[recurso mencionado: .env]" in p


def test_apply_escribe_tras_permiso_con_diff():
    ag, ed, out, sid = montar(files={"/proj/a.py": "viejo"})
    prompt(ag, out, sid, "dame código", mid=10)
    prompt(ag, out, sid, "/apply a.py", mid=11)
    perm = next(p for m, p in ed.calls if m == "session/request_permission")
    assert perm["toolCall"]["kind"] == "edit" and perm["toolCall"]["content"][0] == {"type": "diff", "path": os.path.normpath(CWD + "/a.py"), "newText": "print(1)\n", "oldText": "viejo"}
    assert ed.files["/proj/a.py"] == "print(1)\n" and "Escrito a.py" in texto(ed)
    assert ed.updates[-1].get("status") == "completed" or any(u.get("status") == "completed" for u in ed.updates)


def test_apply_rechazado_no_escribe():
    ag, ed, out, sid = montar(files={"/proj/a.py": "viejo"}, allow=False)
    prompt(ag, out, sid, "dame código", mid=10)
    prompt(ag, out, sid, "/apply a.py", mid=11)
    assert ed.files["/proj/a.py"] == "viejo" and not any(c[0] == "fs/write_text_file" for c in ed.calls) and "No se ha escrito" in texto(ed)


def test_apply_sin_bloque_o_fuera_del_proyecto():
    ag, ed, out, sid = montar()
    prompt(ag, out, sid, "/apply a.py", mid=10)
    assert "no tiene ningún bloque" in texto(ed)
    prompt(ag, out, sid, "/apply ../fuera.py", mid=11)
    assert "No escribo" in texto(ed) and not any(c[0] == "fs/write_text_file" for c in ed.calls)


def test_run_pide_permiso_usa_el_terminal_y_guarda_la_salida():
    ag, ed, out, sid = montar(output="3 passed\n")
    prompt(ag, out, sid, '/run pytest -q "mi carpeta"')
    t = ed.tools()
    assert t.index("session/request_permission") < t.index("terminal/create") < t.index("terminal/output") < t.index("terminal/release")
    crea = next(p for m, p in ed.calls if m == "terminal/create")
    assert crea["command"] == "pytest" and crea["args"] == ["-q", "mi carpeta"] and crea["cwd"] == "/proj"
    assert "código 0" in texto(ed) and "3 passed" in ag.sessions[sid]["history"][-1]["content"]


def test_run_bloqueado_o_rechazado_o_sin_evaluacion_no_ejecuta():
    for post, kw, msg in [(lambda *a, **k: {"blocked": ["sudo"], "warnings": []}, {}, "bloqueado"),
                          (lambda *a, **k: {"error": "refused"}, {}, "No he podido evaluar"),
                          (None, {"allow": False}, "No se ha ejecutado")]:
        ag, ed, out, sid = montar(post=post, **kw)
        prompt(ag, out, sid, "/run sudo ls")
        assert not any(c[0] == "terminal/create" for c in ed.calls) and msg in texto(ed)


def test_run_incluye_avisos_en_el_permiso():
    ag, ed, out, sid = montar(post=lambda *a, **k: {"blocked": [], "warnings": ["usa la red"]})
    prompt(ag, out, sid, "/run curl x")
    perm = next(p for m, p in ed.calls if m == "session/request_permission")
    assert "usa la red" in perm["toolCall"]["title"] and perm["toolCall"]["kind"] == "execute"


def test_comando_sin_capacidad_del_editor():
    ag, ed, out, sid = montar(caps={"fs": {"readTextFile": True}})
    prompt(ag, out, sid, "/run ls")
    assert "no ha declarado" in texto(ed) and not any(c[0].startswith("terminal") for c in ed.calls)


def test_editor_que_se_va_no_cuelga_al_agente():
    out = io.StringIO()
    ag = cli.AcpAgent("http://b", out=out, stream=lambda *a: None)
    ag.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"clientCapabilities": {"fs": {"readTextFile": True}}}})
    ag.handle({"jsonrpc": "2.0", "id": 1, "method": "session/new", "params": {"cwd": CWD}})
    sid = next(json.loads(x) for x in out.getvalue().splitlines() if '"sessionId"' in x)["result"]["sessionId"]
    ag.handle({"jsonrpc": "2.0", "id": 2, "method": "session/prompt", "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "/read a.py"}]}})
    for _ in range(100):
        if '"fs/read_text_file"' in out.getvalue():
            break
        threading.Event().wait(0.02)
    ag.fail_pending()
    for t in ag.threads:
        t.join(5)
    assert not any(t.is_alive() for t in ag.threads) and "No puedo leer" in out.getvalue()


def test_rutas_uri():
    assert cli.acp_resolve_path(CWD, URI + "proj/a%20b.py") == os.path.normpath(CWD + "/a b.py")
    assert cli.acp_resolve_path(CWD, "") is None and cli.acp_resolve_path(CWD, CWD) is None


def test_ruta_assess_del_backend(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        assert c.post("/api/agent/assess", json={"command": "sudo ls"}).json()["blocked"]
        r = c.post("/api/agent/assess", json={"command": "curl http://x"}).json()
        assert not r["blocked"] and r["warnings"] and r["sandbox"]
        assert c.post("/api/agent/assess", json={"command": ""}).json()["blocked"]
