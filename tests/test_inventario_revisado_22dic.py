"""Rutas y ajustes que el inventario (QA-01) tenía «sin revisar»: cada uno con su camino bueno y el rechazo que importa."""
import base64
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

FRONT = Path(__file__).resolve().parents[1] / "frontend"


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as c:
        yield c


def _punto(conv="c1"):
    """Un turno que modifica a.txt y crea b.txt. → (workspace, id del punto)."""
    from app.routes.files import _ws
    ws = _ws()
    ws.write("a.txt", "uno\n")
    ws.checkpoint = ws.versions.begin(conv, "turno", "agente")
    ws.write("a.txt", "dos\n", overwrite=True)
    ws.write("b.txt", "nuevo\n")
    return ws, ws.checkpoint


def test_manifiesto_y_restauracion_confirmada(cliente):
    ws, cp = _punto()
    url = f"/api/files/checkpoints/{cp}"
    man = cliente.get(f"{url}/manifest", params={"conv": "c1"}).json()
    assert {c["path"] for c in man["changes"]} == {"a.txt", "b.txt"}
    assert cliente.get(f"{url}/manifest", params={"conv": "otra"}).status_code == 400              # el punto es de su conversación
    malo = {"conv": "c1", "manifest": {**man, "created": 0}, "paths": ["a.txt"]}
    assert cliente.post(f"{url}/confirm", json=malo).status_code == 400 and ws.read("a.txt") == "dos\n"      # lo revisado ya no es lo que hay
    assert cliente.post(f"{url}/confirm", json={"conv": "c1", "manifest": man, "paths": ["../x"]}).status_code == 400
    assert cliente.post(f"{url}/confirm", json={"conv": "c1", "manifest": man, "paths": "a.txt"}).status_code == 400
    r = cliente.post(f"{url}/confirm", json={"conv": "c1", "manifest": man, "paths": ["a.txt"]})
    assert r.status_code == 200, r.text
    assert ws.read("a.txt") == "uno\n" and ws.read("b.txt") == "nuevo\n"                           # solo lo elegido


def test_restaurar_no_pisa_lo_editado_a_mano(cliente):
    ws, cp = _punto()
    man = cliente.get(f"/api/files/checkpoints/{cp}/manifest", params={"conv": "c1"}).json()
    (Path(ws.root) / "a.txt").write_text("a mano\n", encoding="utf-8")
    r = cliente.post(f"/api/files/checkpoints/{cp}/confirm", json={"conv": "c1", "manifest": man, "paths": ["a.txt"]})
    assert r.status_code == 409 and r.json()["conflicts"] == ["a.txt"] and "-a mano" in r.json()["diff"]["a.txt"]
    assert ws.read("a.txt") == "a mano\n"


def test_versiones_de_un_borrador_solo_de_su_conversacion(cliente):
    _punto()
    url, q = "/api/files/versions/draft", {"path": "a.txt", "conv": "c1"}
    v = cliente.get(url, params=q).json()["versions"]
    assert cliente.get(url, params={**q, "change": v[0]["id"]}).json() == {"draft": "dos\n"}
    assert cliente.get(url, params={**q, "conv": "otra"}).json()["versions"] == []
    assert cliente.get(url, params={**q, "conv": "otra", "change": v[0]["id"]}).status_code == 400
    assert cliente.get(url, params={**q, "path": "../a.txt"}).status_code == 400


def test_aclaracion_a_un_turno_en_marcha(cliente, monkeypatch):
    import threading

    from app.routes import agent
    job = SimpleNamespace(id="job22dic", status="running", cancel=threading.Event(), meta={"conv": "c1", "incognito": True})
    monkeypatch.setattr(agent, "_jobs", lambda _r: SimpleNamespace(get=lambda i: job if i == job.id else None))
    url, ok = f"/api/agent/jobs/{job.id}/clarify", {"conv": "c1", "text": " en azul ", "id": "m1"}
    r = cliente.post(url, json=ok)
    assert r.status_code == 200 and r.json()["id"] == "m1", r.text
    from app.core.runs.mailbox_registry import mailbox_for
    assert [m["text"] for m in mailbox_for(job.id, incognito=True).pending()] == ["en azul"]
    assert cliente.post(url, json={**ok, "conv": "otra"}).status_code == 404
    assert cliente.post(url, json={**ok, "text": " "}).status_code == 400 and cliente.post(url, json={**ok, "id": "../x"}).status_code == 400
    job.status = "done"
    assert cliente.post(url, json=ok).status_code == 409


def test_abrir_carpeta_y_revisar_reglas_del_proyecto(cliente, monkeypatch):
    from app.core import storage_report
    abiertas = []
    monkeypatch.setattr(storage_report, "open_in_file_manager", lambda p: abiertas.append(Path(p)) or True)
    pid = "prueba22dic"
    assert cliente.post("/api/projects", json={"id": pid, "name": "Prueba"}).status_code == 200
    b64 = lambda s: base64.b64encode(s.encode()).decode()  # noqa: E731
    cliente.post(f"/api/projects/{pid}/files", json={"files": [{"path": "a.txt", "content_b64": b64("hola")}]})
    assert cliente.post(f"/api/projects/{pid}/open-folder").json() == {"opened": True}
    assert abiertas[0].parts[-3:] == ("projects", pid, "files")
    assert cliente.post("/api/projects/noexiste/open-folder").status_code == 404 and len(abiertas) == 1

    url = f"/api/projects/{pid}/rules-preview"
    r = cliente.post(url, json={"path": "AGENTS.md", "content_b64": b64("Usa tabuladores\n")}).json()
    assert "+Usa tabuladores" in r["diff"] and r["same"] is False and len(r["fingerprint"]) == 64
    assert not list(abiertas[0].glob("AGENTS.md"))                                                   # solo enseña: no escribe
    for malo in ({"path": "otro.md", "content_b64": b64("x")}, {"path": "../AGENTS.md", "content_b64": b64("x")}, {"path": "AGENTS.md", "content_b64": "%%"}, {}):
        assert cliente.post(url, json=malo).status_code >= 400, malo


@pytest.mark.skipif(not shutil.which("node"), reason="falta node")
def test_cada_ajuste_se_guarda_y_se_recupera():
    r = subprocess.run(["node", "--test", "test/settings_persist.test.mjs"], cwd=FRONT, capture_output=True, text=True, encoding="utf-8", timeout=90, check=False)
    assert r.returncode == 0, r.stdout[-3000:]


def test_el_interprete_de_fuera_del_sistema_se_monta_solo_el(tmp_path):
    from app.execution import sandbox as sb
    exe = tmp_path / "bin" / "lua"
    exe.parent.mkdir()
    (exe.parent / "privado.txt").write_text("x", encoding="utf-8")
    exe.write_text("", encoding="utf-8")
    assert sb._interpreter_mount(str(exe)) == ["--ro-bind", str(exe.resolve()), str(exe)]         # el archivo, no su carpeta
    assert sb._interpreter_mount("/usr/bin/env") == [] and sb._interpreter_mount(None) == [] and sb._interpreter_mount("lua") == []
