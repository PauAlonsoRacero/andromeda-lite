"""Archivos Windows-1252 / Latin-1 (DECISIONES-maestro-ver4.2, 30-nov): se leen y se editan conservando su codificación.

Antes: «el archivo no es texto UTF-8». Ahora: UTF-8 (±BOM) primero; si no, y no parece binario, Windows-1252; Latin-1 solo si hay
bytes que cp1252 no define. Al escribir/editar/añadir se reescribe en LA MISMA codificación (y con sus finales de línea y BOM); si
el texto nuevo no cabe, error con los caracteres y la opción explícita `to_utf8`. Se comprueban BYTES en disco.
"""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from app.agent.tools import ToolContext, ToolError, default_registry
from app.core import text_encoding as te
from app.core.workspace import Workspace, WorkspaceEncodingError, WorkspaceError

TXT = "Año: ñ €   “comillas” á\r\nSegunda línea\r\n"          # NBSP incluido (0xA0 en cp1252)
REG = default_registry()


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "turno", "agente")
    return w


def _cp(ws, rel="viejo.txt", texto=TXT, enc="cp1252"):
    data = texto.encode(enc)
    (ws.root / rel).write_bytes(data)
    return data


# ── detección ─────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("data,enc", [
    ("ñ € “” á".encode("utf-8"), "utf-8"),
    (b"\xef\xbb\xbf" + "ñ".encode("utf-8"), "utf-8"),
    ("ñ € “” á".encode("cp1252"), "cp1252"),
    ("ñ á".encode("latin-1") + b"\x81", "latin-1"),                    # 0x81 no existe en cp1252
    (b"hola ascii", "utf-8"),
])
def test_deteccion_conservadora(data, enc):
    assert te.detect(data) == enc


@pytest.mark.parametrize("data", [b"\x89PNG\r\n\x1a\n\x00\x00", b"texto\x00con nulo", b"%PDF-1.7\n\xe2\xe3\xcf\xd3",
                                  bytes(range(1, 32)) * 4 + b"\xff\xfe"])
def test_binarios_siguen_rechazados(ws, data):
    (ws.root / "b.bin").write_bytes(data)
    assert te.detect(data) is None
    with pytest.raises(WorkspaceError, match="no es texto"):
        ws.read("b.bin")


# ── workspace: leer y escribir en la misma codificación ───────────────────────────────────────────────────────────────
def test_leer_y_reescribir_cp1252_conserva_bytes(ws):
    data = _cp(ws)
    assert ws.read("viejo.txt") == TXT and ws.encoding_of("viejo.txt") == "cp1252"
    ws.write("viejo.txt", ws.read("viejo.txt"))
    assert (ws.root / "viejo.txt").read_bytes() == data                # sin cambios: bytes idénticos
    ws.write("viejo.txt", TXT.replace("Segunda", "Señora"))
    assert (ws.root / "viejo.txt").read_bytes() == TXT.replace("Segunda", "Señora").encode("cp1252")


def test_latin1_se_conserva(ws):
    data = "niño á\x81\n".encode("latin-1")
    (ws.root / "l1.txt").write_bytes(data)
    assert ws.encoding_of("l1.txt") == "latin-1"
    ws.write("l1.txt", ws.read("l1.txt").replace("niño", "niña"))
    assert (ws.root / "l1.txt").read_bytes() == data.replace("niño".encode("latin-1"), "niña".encode("latin-1"))
    with pytest.raises(WorkspaceEncodingError, match="€"):           # € no existe en latin-1
        ws.write("l1.txt", "precio 5 €\n")


def test_caracteres_que_no_caben_dan_error_claro_y_no_tocan_el_archivo(ws):
    data = _cp(ws)
    with pytest.raises(WorkspaceEncodingError) as e:
        ws.write("viejo.txt", TXT + "emoji 😀 flecha →\r\n")
    assert e.value.encoding == "cp1252" and e.value.chars == ["😀", "→"]
    assert "Windows-1252" in str(e.value) and "to_utf8" in str(e.value) and "?" in str(e.value)
    assert (ws.root / "viejo.txt").read_bytes() == data                # nada escrito, nada de «?»
    ws.write("viejo.txt", TXT + "emoji 😀\r\n", to_utf8=True)            # conversión explícita
    assert (ws.root / "viejo.txt").read_bytes() == (TXT + "emoji 😀\r\n").encode("utf-8")


def test_utf8_con_bom_y_archivos_nuevos_siguen_en_utf8(ws):
    (ws.root / "bom.txt").write_bytes(b"\xef\xbb\xbfhola\r\n")
    ws.write("bom.txt", ws.read("bom.txt").replace("hola", "adiós"))
    assert (ws.root / "bom.txt").read_bytes() == b"\xef\xbb\xbf" + "adiós\r\n".encode("utf-8")
    ws.write("nuevo.txt", "ñ €")
    assert (ws.root / "nuevo.txt").read_bytes() == "ñ €".encode("utf-8")


def test_lectura_por_tramos_cp1252(ws):
    _cp(ws)
    txt, meta = ws.read_range("viejo.txt", 1, 1)
    assert txt == TXT.split("\r\n")[0] and meta["total"] == 2
    assert ws.read_range("viejo.txt")[0].startswith("Año: ñ €")


# ── herramientas del agente ───────────────────────────────────────────────────────────────────────────────────────────
def test_read_edit_write_file_del_agente_conservan_cp1252(ws):
    _cp(ws)
    ctx = ToolContext(ws)
    salida = REG.call("read_file", {"path": "viejo.txt"}, ctx, "act")
    assert "“comillas”" in salida and "Windows-1252" in salida
    REG.call("edit_file", {"path": "viejo.txt", "find": "Segunda línea", "replace": "Línea “nueva” ñ €"}, ctx, "act")
    esperado = TXT.replace("Segunda línea", "Línea “nueva” ñ €").encode("cp1252")
    assert (ws.root / "viejo.txt").read_bytes() == esperado and b"\r\n" in esperado and b"?" not in esperado
    with pytest.raises((ToolError, WorkspaceError), match="to_utf8"):
        REG.call("edit_file", {"path": "viejo.txt", "find": "Año: ñ", "replace": "Año: ñ 😀"}, ctx, "act")
    assert (ws.root / "viejo.txt").read_bytes() == esperado
    REG.call("edit_file", {"path": "viejo.txt", "find": "Año", "replace": "Año 😀", "to_utf8": True}, ctx, "act")
    assert (ws.root / "viejo.txt").read_bytes().decode("utf-8").startswith("Año 😀")
    _cp(ws, "w.txt")
    REG.call("write_file", {"path": "w.txt", "content": "ñ “x” €\r\n"}, ctx, "act")
    assert (ws.root / "w.txt").read_bytes() == "ñ “x” €\r\n".encode("cp1252")


# ── bloques andromeda:* (file_actions): editar y añadir ───────────────────────────────────────────────────────────────
def test_file_actions_editar_y_anadir_conservan_cp1252_y_crlf(ws):
    from app.core.file_actions import execute_actions
    _cp(ws)
    r = execute_actions('```andromeda:edit path="viejo.txt" find="Segunda" replace="Tercera ñ"\n```', ws)
    assert all(x.ok for x in r), r
    r = execute_actions('```andromeda:append path="viejo.txt"\nAñadido “€”\n```', ws)
    assert all(x.ok for x in r), r
    assert (ws.root / "viejo.txt").read_bytes() == (TXT.replace("Segunda", "Tercera ñ") + "Añadido “€”").encode("cp1252")
    r = execute_actions('```andromeda:append path="viejo.txt"\n😀\n```', ws)
    assert not r[0].ok and "to_utf8" in r[0].detail


# ── versiones: deshacer devuelve los bytes exactos; el diff es legible ────────────────────────────────────────────────
def test_versiones_restauran_bytes_exactos_y_diff_legible(ws):
    data = _cp(ws)
    ws.checkpoint = ws.versions.begin("c", "t2")
    ws.write("viejo.txt", TXT.replace("Segunda", "Otra"))
    ch = ws.versions.changes(ws.checkpoint)[0]
    d = ws.versions.diff(ch["before"], ch["after"])
    assert "-Segunda línea" in d.replace("\r", "") and "+Otra línea" in d.replace("\r", "") and "�" not in d
    assert not ws.versions.restore(ws.checkpoint)["conflicts"]
    assert (ws.root / "viejo.txt").read_bytes() == data


# ── rutas: vista de archivos y panel de Code ──────────────────────────────────────────────────────────────────────────
@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "rws"))
    (tmp_path / "rws").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771", raise_server_exceptions=False) as c:
        c.headers.update({"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"})
        yield c


def test_ruta_files_lee_y_guarda_en_cp1252(cli, tmp_path):
    f = tmp_path / "rws" / "v.txt"
    f.write_bytes(TXT.encode("cp1252"))
    r = cli.get("/api/files/read", params={"path": "v.txt"})
    assert r.status_code == 200 and r.json()["content"] == TXT and r.json()["encoding"] == "cp1252"
    r = cli.post("/api/files/write", json={"path": "v.txt", "content": TXT + "ñ\r\n"})
    assert r.status_code == 200 and f.read_bytes() == (TXT + "ñ\r\n").encode("cp1252")
    r = cli.post("/api/files/write", json={"path": "v.txt", "content": "→"})
    assert r.status_code == 400 and r.json()["chars"] == ["→"] and r.json()["convert_option"] == "to_utf8"
    assert f.read_bytes() == (TXT + "ñ\r\n").encode("cp1252")
    r = cli.post("/api/files/write", json={"path": "v.txt", "content": "→", "to_utf8": True})
    assert r.status_code == 200 and f.read_bytes() == "→".encode("utf-8")


def test_panel_code_lee_y_guarda_en_cp1252(cli, tmp_path):
    d = tmp_path / "proy"
    d.mkdir()
    f = d / "v.txt"
    f.write_bytes(TXT.encode("cp1252"))
    r = cli.post("/api/code/folders", json={"path": str(d)})
    fid = r.json().get("id") or r.json()["folder"]["id"]
    u = f"/api/code/folders/{fid}/fs/"
    r = cli.get(u + "read", params={"path": "v.txt"}).json()
    assert r["content"] == TXT and r["encoding"] == "cp1252"
    w = cli.put(u + "write", json={"path": "v.txt", "content": TXT.replace("Año", "Año ñ"), "base_hash": r["hash"]})
    assert w.status_code == 200 and f.read_bytes() == TXT.replace("Año", "Año ñ").encode("cp1252")
    w = cli.put(u + "write", json={"path": "v.txt", "content": "😀", "base_hash": w.json()["hash"]})
    assert w.status_code == 400 and w.json()["chars"] == ["😀"]
