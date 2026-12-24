"""PANE-04 (backend): archivos de la carpeta de Code — árbol perezoso, lectura, escritura con conflicto, versiones y búsqueda."""
import os

import pytest
from starlette.testclient import TestClient


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771", raise_server_exceptions=False) as c:
        c.headers.update({"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"})
        yield c


@pytest.fixture
def proj(cli, tmp_path):
    d = tmp_path / "proy"
    (d / "src").mkdir(parents=True)
    (d / "node_modules" / "x").mkdir(parents=True)
    (d / "src" / "app.py").write_text("print('hola')\n# TODO arreglar\n", encoding="utf-8")
    (d / "README.md").write_text("# Proyecto\n", encoding="utf-8")
    (d / ".env").write_text("TOKEN=secreto\n", encoding="utf-8")
    (d / "bin.dat").write_bytes(b"\x00\x01\x02" * 10)
    (d / "node_modules" / "x" / "lib.js").write_text("TODO oculto\n", encoding="utf-8")
    r = cli.post("/api/code/folders", json={"path": str(d)})
    assert r.status_code in (200, 201), r.text
    return r.json().get("id") or r.json()["folder"]["id"], d


def U(fid, tail):
    return f"/api/code/folders/{fid}/fs/{tail}"


def test_arbol_perezoso_carpetas_primero_y_marca_sensibles(cli, proj):
    fid, _ = proj
    r = cli.get(U(fid, "tree")).json()
    names = [e["name"] for e in r["entries"]]
    assert names[:2] == ["node_modules", "src"] and "README.md" in names           # carpetas primero, orden alfabético
    assert next(e for e in r["entries"] if e["name"] == ".env")["sensitive"] is True
    assert next(e for e in r["entries"] if e["name"] == "node_modules")["skipped"] is True
    sub = cli.get(U(fid, "tree"), params={"path": "src"}).json()
    assert [e["name"] for e in sub["entries"]] == ["app.py"] and sub["warn"] is None


def test_no_se_sale_de_la_carpeta(cli, proj, tmp_path):
    fid, _ = proj
    (tmp_path / "fuera.txt").write_text("secreto", encoding="utf-8")
    for bad in ("../fuera.txt", "/etc/passwd", "src/../../fuera.txt"):
        assert cli.get(U(fid, "read"), params={"path": bad}).status_code in (400, 404)
        assert cli.put(U(fid, "write"), json={"path": bad, "content": "x"}).status_code in (400, 404)
    assert cli.get(U(fid, "tree"), params={"path": ".."}).status_code in (400, 404)


def test_leer_texto_binario_y_sensible_de_solo_lectura(cli, proj):
    fid, _ = proj
    a = cli.get(U(fid, "read"), params={"path": "src/app.py"}).json()
    assert "hola" in a["content"] and a["readonly"] is False and len(a["hash"]) == 20
    assert cli.get(U(fid, "read"), params={"path": "bin.dat"}).json()["binary"] is True
    env = cli.get(U(fid, "read"), params={"path": ".env"}).json()
    assert env["readonly"] is True and env["sensitive"] is True
    r = cli.put(U(fid, "write"), json={"path": ".env", "content": "X=1", "base_hash": env["hash"]})
    assert r.status_code == 403 and r.json()["error_key"] == "pane.files_readonly"


def test_escribir_con_hash_guarda_y_conflicto_no_pisa(cli, proj):
    fid, d = proj
    a = cli.get(U(fid, "read"), params={"path": "README.md"}).json()
    ok = cli.put(U(fid, "write"), json={"path": "README.md", "content": "# Nuevo\n", "base_hash": a["hash"]})
    assert ok.status_code == 200 and (d / "README.md").read_text(encoding="utf-8") == "# Nuevo\n"
    # alguien (el agente, otro editor) cambió el archivo: el hash viejo ya no vale
    (d / "README.md").write_text("# Cambiado por fuera\n", encoding="utf-8")
    c = cli.put(U(fid, "write"), json={"path": "README.md", "content": "# Mío\n", "base_hash": ok.json()["hash"]})
    assert c.status_code == 409 and c.json()["conflict"] is True and "fuera" in c.json()["current"]
    assert (d / "README.md").read_text(encoding="utf-8") == "# Cambiado por fuera\n"          # nada pisado
    f = cli.put(U(fid, "write"), json={"path": "README.md", "content": "# Mío\n", "base_hash": "", "force": True})
    assert f.status_code == 200 and (d / "README.md").read_text(encoding="utf-8") == "# Mío\n"
    assert not [p for p in d.iterdir() if p.name.startswith(".andromeda-")]                    # sin temporales colgando


def test_versiones_guardan_lo_anterior_con_tope(cli, proj):
    fid, _ = proj
    h = cli.get(U(fid, "read"), params={"path": "README.md"}).json()["hash"]
    for i in range(8):
        h = cli.put(U(fid, "write"), json={"path": "README.md", "content": f"v{i}\n", "base_hash": h}).json()["hash"]
    v = cli.get(U(fid, "versions"), params={"path": "README.md"}).json()["versions"]
    assert 1 <= len(v) <= 5 and all("content" in x for x in v)
    assert "v6\n" in [x["content"] for x in v]                                                  # lo inmediatamente anterior está


def test_crear_archivo_nuevo_en_subcarpeta(cli, proj):
    fid, d = proj
    r = cli.put(U(fid, "write"), json={"path": "nuevo/dir/a.txt", "content": "hola"})
    assert r.status_code == 200 and (d / "nuevo/dir/a.txt").read_text() == "hola"


def test_buscar_por_nombre_y_contenido_sin_node_modules_ni_sensibles(cli, proj):
    fid, _ = proj
    n = cli.get(U(fid, "search"), params={"q": "readme"}).json()["hits"]
    assert [h["path"] for h in n] == ["README.md"]
    c = cli.get(U(fid, "search"), params={"q": "todo", "content": "true"}).json()["hits"]
    assert [(h["path"], h["line"]) for h in c] == [("src/app.py", 2)]                           # no entra en node_modules
    s = cli.get(U(fid, "search"), params={"q": "secreto", "content": "true"}).json()["hits"]
    assert s == []                                                                              # los sensibles no se rastrean
    assert cli.get(U(fid, "search"), params={"q": "  "}).json()["hits"] == []


def test_aviso_de_carpeta_demasiado_amplia(tmp_path):
    from pathlib import Path

    from app.routes.codefiles import scope_warning
    assert scope_warning(Path.home()) == "broad_home" and scope_warning(Path(os.path.abspath(os.sep))) == "broad_home"
    assert scope_warning(tmp_path) is None


def test_token_obligatorio_para_escribir(cli, proj):
    fid, _ = proj
    r = cli.put(U(fid, "write"), json={"path": "x.txt", "content": "x"}, headers={"X-Andromeda-Token": "falso"})
    assert r.status_code in (401, 403)


def test_open_in_con_carpeta_de_code_y_sin_salirse(cli, proj, monkeypatch):
    fid, _ = proj
    lanzados = []
    monkeypatch.setattr("subprocess.Popen", lambda argv, **k: lanzados.append(argv))
    monkeypatch.setattr("app.routes.files._open_in_argv", lambda app_id, target: ["abrir", str(target)])
    ok = cli.post("/api/files/open-in", json={"path": "src/app.py", "app": "reveal", "folder": fid})
    assert ok.status_code == 200 and lanzados and lanzados[0][1].replace("\\", "/").endswith("src/app.py")
    assert cli.post("/api/files/open-in", json={"path": "../fuera", "app": "default", "folder": fid}).status_code in (400, 404)
    assert cli.post("/api/files/open-in", json={"path": "x", "app": "default", "folder": "nope"}).status_code == 404


def test_csp_solo_enmarca_loopback():
    from app.middleware_security import content_security_policy
    csp = content_security_policy("<html></html>")
    fs = next(x for x in csp.split("; ") if x.startswith("frame-src"))
    assert fs == "frame-src 'self' http://localhost:* http://127.0.0.1:*" and "https:" not in fs and "*." not in fs


def test_ventana_externa_solo_abre_el_backend_local_con_datos_validos():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("desktop_mod", Path(__file__).resolve().parents[1] / "desktop.py")
    src = spec.loader.get_source("desktop_mod") if spec and spec.loader else ""
    ns: dict = {}
    start = src.index("_DOCK_TABS = ")
    end = src.index("def ventana_inicial")
    exec(src[start:end], ns)  # noqa: S102 - solo la función pura, sin importar pywebview
    f = ns["dock_window_url"]
    assert f(8771, "terminal", "abcdef012345") == "http://127.0.0.1:8771/?dock=terminal&term=abcdef012345"
    assert f(8771, "files") == "http://127.0.0.1:8771/?dock=files"
    for bad in (("terminal", "../x"), ("terminal", "ABCDEF012345"), ("otro", ""), ("http://evil", "")):
        assert f(8771, *bad) is None
    assert f(0, "files") is None and f("8771", "files") is None and f(70000, "files") is None
