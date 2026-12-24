"""UI-B: terminal de Code de punta a punta (WebSocket real con TestClient): varias pestañas en la carpeta de la sesión,
«matar» con la conexión abierta avisa con {type: exit} (la interfaz no reintenta en bucle) y una carpeta que ya no existe
responde 410 err.folder_missing en vez de romper."""
import json
import shutil

from tests.test_v10_pane_backend import WSH, _folder, _hello, _leer, cli, pytestmark_posix  # noqa: F401 — fixture


@pytestmark_posix
def test_dos_pestanas_en_la_carpeta_de_la_sesion_y_kill_avisa(cli, tmp_path):  # noqa: F811
    fid, d = _folder(cli, tmp_path)
    a = cli.post("/api/code/terminals", json={"folder": fid, "isolated": False, "cols": 90, "rows": 20}).json()
    b = cli.post("/api/code/terminals", json={"folder": fid, "isolated": False}).json()
    assert a["id"] != b["id"] and a["cwd"] == b["cwd"] == str(d.resolve())
    vivas = cli.get("/api/code/terminals", params={"folder": fid}).json()["terminals"]
    assert {a["id"], b["id"]} <= {t["id"] for t in vivas}
    with cli.websocket_connect("/api/code/terminal/ws", headers=WSH) as ws:
        ws.send_text(_hello(cli, b["id"]))
        assert json.loads(ws.receive_text())["type"] == "ready"
        ws.send_text(json.dumps({"type": "input", "data": "pwd\n"}))
        assert str(d.resolve()).encode() in _leer(ws, str(d.resolve()).encode())
        assert cli.delete(f"/api/code/terminals/{b['id']}", params={"force": "true"}).status_code == 200
        fin = None
        for _ in range(200):
            m = ws.receive()
            if m.get("text"):
                fin = json.loads(m["text"])
                break
        assert fin and fin["type"] == "exit"
    assert cli.delete(f"/api/code/terminals/{a['id']}", params={"force": "true"}).status_code == 200


def test_carpeta_borrada_responde_410_y_no_abre_terminal(cli, tmp_path):  # noqa: F811
    fid, d = _folder(cli, tmp_path)
    shutil.rmtree(d)
    r = cli.post("/api/code/terminals", json={"folder": fid})
    assert r.status_code == 410 and r.json()["detail"]["error_key"] == "err.folder_missing"
    f = {x["id"]: x for x in cli.get("/api/code/folders").json()["folders"]}
    assert f[fid]["missing"] is True                                   # se marca, no se borra (puede ser un disco desmontado)
