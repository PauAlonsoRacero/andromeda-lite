"""AME-030: exec/install de entornos exigen un recibo (hash de entorno+acción+argv/artefacto, TTL, un uso); `confirm:true` no basta."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import environments as R

ENV = SimpleNamespace(id="docker:linux", can_exec=True, can_install=True)


@pytest.fixture
def cli(monkeypatch):
    llamadas = []
    monkeypatch.setattr(R.envs, "find", lambda i: ENV if i == ENV.id else None)
    monkeypatch.setattr(R.envs, "run_exec", lambda env, argv: llamadas.append(list(argv)) or {"output": "ok"})
    R._receipts.clear()
    app = FastAPI()
    app.include_router(R.router, prefix="/api/code/environments")
    c = TestClient(app)
    c.llamadas = llamadas
    return c


def _rec(c, argv):
    return c.post("/api/code/environments/docker:linux/receipt", json={"confirm": True, "action": "exec", "argv": argv}).json()["receipt"]


def test_confirm_solo_no_ejecuta(cli):
    r = cli.post("/api/code/environments/docker:linux/exec", json={"confirm": True, "argv": ["ls"]})
    assert r.status_code == 428 and r.json()["reason"] == "receipt_required" and cli.llamadas == []


def test_recibo_valido_un_solo_uso(cli):
    rec = _rec(cli, ["echo", "hola"])
    b = {"confirm": True, "argv": ["echo", "hola"], "receipt": rec}
    assert cli.post("/api/code/environments/docker:linux/exec", json=b).status_code == 200
    assert cli.post("/api/code/environments/docker:linux/exec", json=b).status_code == 403      # reutilizado
    assert cli.llamadas == [["echo", "hola"]]


def test_argv_distinto_se_rechaza_y_gasta_el_recibo(cli):
    rec = _rec(cli, ["echo", "hola"])
    assert cli.post("/api/code/environments/docker:linux/exec", json={"confirm": True, "argv": ["rm", "-rf", "x"], "receipt": rec}).status_code == 403
    assert cli.post("/api/code/environments/docker:linux/exec", json={"confirm": True, "argv": ["echo", "hola"], "receipt": rec}).status_code == 403
    assert cli.llamadas == []


def test_recibo_caducado_y_de_otra_accion():
    t0 = 1000.0
    tok = R.issue_receipt("e", "exec", ["a"], now=t0)
    assert R.consume_receipt(tok, "e", "exec", ["a"], now=t0 + R.RECEIPT_TTL + 1) is False
    tok = R.issue_receipt("e", "exec", ["a"], now=t0)
    assert R.consume_receipt(tok, "e", "install", ["a"], now=t0 + 1) is False
    tok = R.issue_receipt("e", "exec", ["a"], now=t0)
    assert R.consume_receipt(tok, "otro", "exec", ["a"], now=t0 + 1) is False
    tok = R.issue_receipt("e", "exec", ["a"], now=t0)
    assert R.consume_receipt(tok, "e", "exec", ["a"], now=t0 + 1) is True
    assert R.consume_receipt("", "e", "exec", ["a"]) is False and R.consume_receipt(None, "e", "exec", ["a"]) is False


def test_emitir_recibo_exige_confirm_y_argv_valido(cli):
    u = "/api/code/environments/docker:linux/receipt"
    assert cli.post(u, json={"action": "exec", "argv": ["ls"]}).status_code == 428
    assert cli.post(u, json={"confirm": True, "action": "exec", "argv": "ls"}).status_code == 422
    assert cli.post(u, json={"confirm": True, "action": "stop"}).status_code == 422


def test_install_ligado_al_artefacto(cli, monkeypatch, tmp_path):
    app = tmp_path / "a.apk"
    app.write_bytes(b"v1")
    monkeypatch.setattr(R, "_resolver_app", lambda body: app)
    instalados = []
    monkeypatch.setattr(R.envs, "install_app", lambda env, a: instalados.append(a))
    u = "/api/code/environments/docker:linux"
    body = {"confirm": True, "folder": "f", "path": "a.apk"}
    assert cli.post(u + "/install", json=body).status_code == 428
    rec = cli.post(u + "/receipt", json={**body, "action": "install"}).json()["receipt"]
    app.write_bytes(b"v2-modificado")                                   # el artefacto cambia tras aprobar
    assert cli.post(u + "/install", json={**body, "receipt": rec}).status_code == 403 and instalados == []
    rec = cli.post(u + "/receipt", json={**body, "action": "install"}).json()["receipt"]
    assert cli.post(u + "/install", json={**body, "receipt": rec}).status_code == 200 and instalados == [app]
