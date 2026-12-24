"""CC-28 (C4): `.worktreeinclude` — copia selectiva a un worktree; .env no se copia salvo lista explícita; sin traversal ni enlaces."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.core import worktree_include as wi  # noqa: E402


@pytest.fixture()
def par(tmp_path):
    s, d = tmp_path / "repo", tmp_path / "repo-wt-x"
    s.mkdir(); d.mkdir()
    (s / ".env").write_text("TOKEN=sk-canario-123\n")
    (s / ".env.local").write_text("X=1\n")
    (s / "config").mkdir()
    (s / "config" / "local.toml").write_text("a=1\n")
    (s / "cache").mkdir()
    (s / "cache" / "m.bin").write_bytes(b"0" * 100)
    (s / "src").mkdir()
    (s / "src" / "app.py").write_text("print(1)\n")
    (s / ".ssh").mkdir()
    (s / ".ssh" / "id_rsa").write_text("PRIVATE")
    return s, d


def _ap(s, d, txt, tmp):
    pl = wi.plan(s, d, txt)
    return pl, wi.apply(s, d, pl["fingerprint"], tmp / "man", txt)


def test_env_no_se_copia_con_comodin_ni_sin_lista(par, tmp_path):
    s, d = par
    _, res = _ap(s, d, "config/local.toml\n.env*\n*.local\n", tmp_path)
    assert res["copied"] == ["config/local.toml"]
    assert not (d / ".env").exists() and not (d / ".env.local").exists()


def test_env_se_copia_solo_con_lista_explicita(par, tmp_path):
    s, d = par
    pl, res = _ap(s, d, ".env\n", tmp_path)
    assert res["copied"] == [".env"] and (d / ".env").read_text().startswith("TOKEN")
    assert [i for i in pl["items"] if i["path"] == ".env"][0]["reason"].startswith("secreto copiado por lista explícita")


def test_sin_archivo_no_se_copia_nada(par, tmp_path):
    s, d = par
    assert wi.plan(s, d)["copy"] == 0


def test_lee_el_archivo_del_repo(par, tmp_path):
    s, d = par
    (s / wi.FILENAME).write_text("# locales\ncache/\n")
    assert [i["path"] for i in wi.plan(s, d)["items"] if i["action"] == "copy"] == ["cache/m.bin"]


@pytest.mark.parametrize("linea", ["../fuera", "/etc/passwd/../../x", "~/.ssh/id_rsa", "C:\\Windows\\x", "//srv/x", "!src/app.py", "*", "**", ".git/config", ".ssh/id_rsa"])
def test_lineas_peligrosas_se_rechazan_y_se_muestran(par, linea, tmp_path):
    s, d = par
    pl = wi.plan(s, d, linea + "\n")
    assert pl["copy"] == 0 and pl["rejected"] and not (d / ".ssh").exists()


def test_ssh_nunca_ni_con_lista_explicita(par, tmp_path):
    s, d = par
    pl = wi.plan(s, d, "src/../.ssh/id_rsa\n.ssh/id_rsa\n")
    assert pl["copy"] == 0


def test_enlaces_simbolicos_no_se_siguen(par, tmp_path):
    s, d = par
    fuera = tmp_path / "fuera.txt"
    fuera.write_text("SECRETO-AJENO")
    os.symlink(fuera, s / "enlace.txt")
    os.symlink(tmp_path, s / "dirlink")
    pl = wi.plan(s, d, "enlace.txt\ndirlink/*\n")
    assert pl["copy"] == 0
    wi.apply(s, d, pl["fingerprint"], tmp_path / "m", "enlace.txt\ndirlink/*\n")
    assert not (d / "enlace.txt").exists() and not (d / "dirlink").exists()


def test_no_pisa_lo_versionado_y_la_huella_protege(par, tmp_path):
    s, d = par
    (d / "src").mkdir()
    (d / "src" / "app.py").write_text("distinto")
    pl = wi.plan(s, d, "src/app.py\nconfig/local.toml\n")
    assert [i["reason"] for i in pl["items"] if i["path"] == "src/app.py"][0].startswith("ya existe")
    (s / "config" / "otro.toml").write_text("z")
    with pytest.raises(ValueError):
        wi.apply(s, d, "huella-vieja", tmp_path / "m", "config/*\n")


def test_topes_de_tamano(par, tmp_path):
    s, d = par
    (s / "grande.bin").write_bytes(b"0" * (wi.MAX_FILE_BYTES + 1))
    pl = wi.plan(s, d, "grande.bin\n")
    assert pl["copy"] == 0 and "5 MB" in pl["items"][0]["reason"]


def test_limpieza_solo_de_huerfanos_intactos(par, tmp_path):
    s, d = par
    txt = "config/local.toml\ncache/m.bin\n"
    _ap(s, d, txt, tmp_path)
    (d / "cache" / "m.bin").write_bytes(b"editado a mano")
    (s / wi.FILENAME).write_text("src/app.py\n")                    # ya no lista nada de lo copiado
    cp = wi.cleanup_plan(d, tmp_path / "man", src=s)
    assert cp["orphans"] == ["config/local.toml"] and cp["kept"] == ["cache/m.bin"]
    assert wi.cleanup(d, tmp_path / "man", False, src=s)["removed"] == [] and (d / "config" / "local.toml").exists()
    assert wi.cleanup(d, tmp_path / "man", True, src=s)["removed"] == ["config/local.toml"]
    assert (d / "cache" / "m.bin").exists()


def test_manifiesto_manipulado_no_borra_fuera(par, tmp_path):
    import json
    s, d = par
    _ap(s, d, "config/local.toml\n", tmp_path)
    mf = next((tmp_path / "man").glob("*.json"))
    m = json.loads(mf.read_text())
    m["files"].append({"path": "../repo/src/app.py", "sha256": "x"})
    mf.write_text(json.dumps(m))
    assert "../repo/src/app.py" not in wi.cleanup_plan(d, tmp_path / "man", src_text="")["orphans"]
    assert (s / "src" / "app.py").exists()
