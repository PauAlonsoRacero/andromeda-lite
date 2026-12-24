"""Code como Claude Code: las carpetas temporales y de autopruebas se marcan `temp` para no ofrecerlas como «recientes»."""
from app.code.folders import FolderRegistry, is_temp_folder


def test_detecta_temporales_y_autopruebas():
    assert is_temp_folder("/private/var/folders/sz/abc/T/andromeda-selftest-git-1")
    assert is_temp_folder("/var/folders/x/y")
    assert is_temp_folder("/tmp/proyecto")
    assert is_temp_folder("C:\\Users\\pau\\AppData\\Local\\Temp\\x")
    assert is_temp_folder("/Users/pau/Code/x", "andromeda-selftest-abc")
    assert is_temp_folder("/Users/pau/x/pytest-12")
    assert not is_temp_folder("/Users/pau/Downloads/andromeda-lite-1.2-beta")


def test_el_registro_marca_temp_sin_quitarlas(tmp_path):
    reg = FolderRegistry(tmp_path / "datos")
    normal = tmp_path / "home" / "proyecto"
    normal.mkdir(parents=True)
    auto = tmp_path / "home" / "andromeda-selftest-git-x"
    auto.mkdir()
    a = reg.add(str(normal))
    b = reg.add(str(auto))
    assert b["temp"] is True
    marcas = {f["id"]: f["temp"] for f in reg.list()}
    assert marcas[b["id"]] is True                       # sigue en la lista: el usuario puede elegirla a mano
    assert marcas[a["id"]] is is_temp_folder(str(normal))   # tmp_path vive en /tmp en Linux: se marca, pero no se quita
