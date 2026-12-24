"""HAR-01 (Plan Maestro v10): matriz de permisos generada desde el motor; una herramienta nueva sin riesgo declarado
hace fallar la prueba (falla cerrado)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))
import permission_matrix as pm  # noqa: E402

FILAS = pm.matriz()
MAN = json.loads((RAIZ / "tests/manifests/riesgo_herramientas.json").read_text(encoding="utf-8"))


def test_documento_y_manifiesto_al_dia():
    r = subprocess.run([sys.executable, str(RAIZ / "scripts/permission_matrix.py"), "--check"], capture_output=True, text=True, encoding="utf-8",
                       env={"PATH": "/usr/bin:/bin", "ANDROMEDA_ENVIRONMENT": "test", "HOME": str(RAIZ), "USERPROFILE": str(RAIZ), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("fila", FILAS, ids=[f["tool"] for f in FILAS])
def test_matriz_parametrizada(fila):
    assert fila["tool"] in MAN, f"{fila['tool']}: declara su riesgo en tests/manifests/riesgo_herramientas.json"
    assert MAN[fila["tool"]]["risk"] == fila["risk"] and MAN[fila["tool"]]["estado"] == "revisado"
    acciones = {fila[m] for m in pm.MODOS}
    assert acciones <= {"allow", "ask", "deny"}, fila                     # el motor nunca lanza
    if fila["risk"] == "read":
        assert "deny" not in acciones, fila                                # lo de solo lectura nunca se bloquea
    else:
        assert fila["plan"] != "allow", fila                               # plan: nada con efectos sin preguntar
    if fila["risk"] == "execute" or fila["tool"] == "delete":
        # única excepción (1.2): en «auto», run_command pasa sin preguntar un comando de riesgo bajo con aislamiento sin red
        modos = [m for m in pm.MODOS if not (m == "auto" and fila["tool"] == "run_command")]
        assert "allow" not in {fila[m] for m in modos}, fila
    if fila["tool"] == "cli":                                              # H4: motor propio por comando; la orden neutra
        assert acciones == {"deny"}, fila                                  # («ls») no tiene perfil: bloqueada en todo modo
    elif fila["risk"] == "network":
        assert fila["ask"] == fila["accept_edits"] == "ask", fila
    if fila["accept_edits"] == "allow" and fila["risk"] != "read":
        assert fila["tool"] in {"write_file", "edit_file", "apply_patch", "copy", "move"} or fila["category"] == "memory", fila   # HAR-A02: apply_patch = edit_file


def test_auto_sin_aislamiento_no_ejecuta_nada_sin_preguntar(monkeypatch):
    from app.agent import command_risk
    monkeypatch.setattr(command_risk, "isolated", lambda: False)
    fila = next(f for f in pm.matriz() if f["tool"] == "run_command")
    assert fila["auto"] != "allow", fila


def test_herramienta_nueva_sin_declarar_falla_cerrado(monkeypatch):
    from app.agent.tools import Tool
    orig = pm._registro

    def _con_nueva():
        reg = orig()
        reg.register(Tool("borrar_todo", "x", {"type": "object", "properties": {}}, lambda c, a: "", danger="destructive"))
        return reg
    monkeypatch.setattr(pm, "_registro", _con_nueva)
    monkeypatch.setattr(pm, "DOC", RAIZ / "docs/dev/matriz-permisos.md")
    assert pm.main(["--check"]) == 1


def test_la_matriz_no_depende_de_si_este_equipo_tiene_sandbox_o_cli(monkeypatch):
    """En el Mac apareció `cli` (Seatbelt + git) y el documento versionado, generado donde no se registraba, dejó de
    coincidir. La matriz registra `cli` siempre; en el agente real sigue registrándose solo con sandbox y alguna CLI."""
    from app.agent import cli_tool, permission_matrix
    from app.agent.registry import build_registry
    from app.mcp import cli_runner
    monkeypatch.setattr(cli_runner, "available", lambda: False)
    assert "cli" in permission_matrix.registro_completo().names()
    assert "cli" not in build_registry(cli=True).names()
    monkeypatch.setattr(cli_runner, "available", lambda: True)
    monkeypatch.setattr(cli_tool, "installed_profiles", lambda: [])
    assert "cli" not in build_registry(cli=True).names()
