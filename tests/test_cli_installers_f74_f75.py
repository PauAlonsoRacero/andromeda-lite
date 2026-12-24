"""F74 (instaladores del CLI) y F75 (launcher/ e installer/ heredados de la era Docker)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SH = (ROOT / "cli" / "install-cli.sh").read_text(encoding="utf-8")
PS1 = (ROOT / "cli" / "install-cli.ps1").read_text(encoding="utf-8-sig")


def test_f75_launcher_e_installer_heredados_retirados():
    assert not (ROOT / "launcher").exists()
    assert not (ROOT / "installer").exists()


def test_f74_ps1_no_crea_scripts_ps1_ni_toca_el_perfil():
    """Con la política de ejecución Restricted, un .ps1 y el $PROFILE se bloquean."""
    assert "andromeda.ps1" not in PS1
    assert "$PROFILE" not in PS1 and "$profilePath" not in PS1
    assert "andromeda.cmd" in PS1


def test_f74_ps1_no_se_para_a_pedir_enter_ni_define_alias_and():
    assert "Read-Host" not in PS1
    assert "Set-Alias" not in PS1


def test_f74_ps1_avisa_si_python_es_el_alias_de_la_tienda():
    assert "WindowsApps" in PS1
    assert "py -3" in PS1 or "'py'" in PS1 or '"py"' in PS1


def test_f74_ps1_fija_el_python_que_usa_y_lo_dice():
    assert "$pythonExe" in PS1
    # el wrapper usa la ruta resuelta, no el `python` suelto del PATH
    assert 'python "$BinDir' not in PS1


def test_f74_sh_crea_el_rc_si_no_existe_y_cubre_fish():
    assert "fish" in SH
    assert ".zshrc" in SH
    assert "touch" in SH or ">>" in SH
    # ya no se limita a rc existentes
    assert '[ -f "$RCFILE" ] &&' not in SH


def test_f74_sh_exige_python_3_9_o_superior():
    assert "version_info" in SH


def test_f74_sh_avisa_de_que_el_cli_no_se_actualiza_solo():
    assert "actualiza" in SH.lower()
