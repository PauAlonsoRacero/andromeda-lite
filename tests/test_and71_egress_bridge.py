"""AND-71 — puente de salida: los 4 casos de aceptación + límites de exportación + pty fail-closed."""
import os
import stat
import sys
from pathlib import Path

import pytest

from app.core import paths
from app.core.egress_bridge import EgressBlocked, EgressBridge, bridge
from app.core.workspace import Workspace, WorkspaceError

SECRETO = "sk-" + "A1b2C3d4E5f6G7h8I9j0"          # sintético
posix = pytest.mark.skipif(sys.platform == "win32", reason="bit ejecutable POSIX")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    datos = tmp_path / "datos"
    datos.mkdir()
    monkeypatch.setenv(paths.ENV_VAR, str(datos))
    monkeypatch.delenv("ANDROMEDA_EGRESS", raising=False)
    sync = tmp_path / "Dropbox" / "proyecto-a"
    sync.mkdir(parents=True)
    local = tmp_path / "local"
    local.mkdir()
    return datos, sync, local


def _audit(datos: Path) -> str:
    f = datos / "egress_audit.jsonl"
    return f.read_text(encoding="utf-8") if f.exists() else ""


def test_caso1_secreto_en_carpeta_sincronizada_se_bloquea_y_se_audita(env):
    datos, sync, _ = env
    ws = Workspace(root=sync, versions=False)
    with pytest.raises(WorkspaceError, match="salida bloqueada"):
        ws.write("notas.md", f"clave: {SECRETO}")
    assert not (sync / "notas.md").exists()
    log = _audit(datos)
    assert "clave_api" in log and SECRETO not in log           # se audita el tipo, nunca el valor
    ws.write("ok.md", "texto normal")                          # lo demás pasa
    assert (sync / "ok.md").exists()


def test_secreto_en_carpeta_local_solo_se_audita(env):
    datos, _, local = env
    Workspace(root=local, versions=False).write(".env", f"K={SECRETO}")
    assert (local / ".env").exists() and "nombre_secreto" in _audit(datos) and SECRETO not in _audit(datos)


@posix
def test_caso2_ejecutable_en_salida_pide_aprobacion_y_quita_x(env):
    datos, sync, _ = env
    ws = Workspace(root=sync, versions=False)
    with pytest.raises(WorkspaceError, match="ejecutable"):
        ws.write("run.sh", "#!/bin/sh\necho hola\n")
    tok = bridge().grant(sync / "run.sh", b"#!/bin/sh\necho hola\n")
    ws.write("run.sh", "#!/bin/sh\necho hola\n", egress_approval=tok)
    assert not (sync / "run.sh").stat().st_mode & stat.S_IXUSR           # sin +x aun aprobado
    with pytest.raises(WorkspaceError):                                  # la aprobación es de un solo uso
        ws.write("run.sh", "#!/bin/sh\necho otro\n", egress_approval=tok)
    # un archivo normal en la carpeta sincronizada que ya tuviera +x lo pierde
    p = sync / "datos.txt"
    p.write_text("a")
    p.chmod(0o755)
    ws.write("datos.txt", "b")
    assert not p.stat().st_mode & 0o111


def test_caso3_modificar_politica_o_configuracion_exige_aprobacion_externa(env):
    datos, _, local = env
    # a) escritura del workspace sobre un archivo de política dentro de .andromeda
    (local / ".andromeda").mkdir()
    ws = Workspace(root=local, versions=False)
    with pytest.raises(WorkspaceError, match="aprobación"):
        ws.write(".andromeda/policy.json", "{}")
    # b) el motor de política lo deniega aunque exista allow
    from app.agent.policy import ProjectPolicy
    pol = ProjectPolicy(tools_allow=("write_file",))
    assert pol.denies("write_file", {"path": ".andromeda/policy.json"}, local, writes=True)
    assert pol.denies("write_file", {"path": str(datos / "policies.json")}, local, writes=True)
    assert not pol.denies("write_file", {"path": "src/app.py"}, local, writes=True)
    # c) con aprobación externa (token ligado a ruta+contenido) sí
    tok = bridge().grant(local / ".andromeda" / "policy.json", b"{}")
    ws.write(".andromeda/policy.json", "{}", egress_approval=tok)
    assert (local / ".andromeda" / "policy.json").exists()
    # d) el token no vale para otro contenido
    tok2 = bridge().grant(local / ".andromeda" / "policy.json", b"{}")
    with pytest.raises(WorkspaceError):
        ws.write(".andromeda/policy.json", '{"x":1}', egress_approval=tok2)


def test_caso4_directorio_compartido_no_pasa_datos_entre_proyectos(env, tmp_path, monkeypatch):
    datos, _, _ = env
    comp = tmp_path / "compartida"
    monkeypatch.setenv("ANDROMEDA_SHARED_DIRS", str(comp))
    b = bridge()
    b.export(comp, "plan.md", b"datos del proyecto A", project="A")
    assert b.owner_of(comp / "plan.md") == "A"
    with pytest.raises(EgressBlocked):
        b.export(comp, "plan.md", b"sobrescribe B", project="B")
    with pytest.raises(EgressBlocked):
        b.check_read_shared(comp / "plan.md", "B")
    b.check_read_shared(comp / "plan.md", "A")                          # el dueño sí
    assert (comp / "plan.md").read_bytes() == b"datos del proyecto A"
    assert "otro_proyecto" in _audit(datos)


def test_exportacion_tope_de_tamano_y_tipo(env, tmp_path, monkeypatch):
    out = tmp_path / "out"
    b = bridge()
    with pytest.raises(EgressBlocked, match="tipo"):
        b.export(out, "x.exe", b"MZ....", project="A")
    monkeypatch.setenv("ANDROMEDA_EGRESS_MAX_BYTES", "10")
    with pytest.raises(EgressBlocked, match="tope"):
        b.export(out, "g.txt", b"x" * 11, project="A")
    with pytest.raises(EgressBlocked):
        b.export(out, "../escape.txt", b"x", project="A")
    monkeypatch.delenv("ANDROMEDA_EGRESS_MAX_BYTES")
    with pytest.raises(EgressBlocked):
        b.export(out, "s.txt", f"token={SECRETO}".encode(), project="A")
    assert b.export(out, "ok.txt", b"hola", project="A").read_bytes() == b"hola"


def test_modos_audit_y_off(env, monkeypatch):
    _, sync, _ = env
    monkeypatch.setenv("ANDROMEDA_EGRESS", "audit")
    ws = Workspace(root=sync, versions=False)
    ws.write("a.md", SECRETO)                                           # audit: deja pasar y registra
    monkeypatch.setenv("ANDROMEDA_EGRESS", "off")
    ws.write("b.md", SECRETO)
    monkeypatch.setenv("ANDROMEDA_EGRESS", "basura")                    # valor raro → enforce
    with pytest.raises(WorkspaceError):
        ws.write("c.md", SECRETO)


def test_instancia_propia_usa_su_carpeta(tmp_path):
    b = EgressBridge(tmp_path / "d")
    assert b.protected_reason(tmp_path / "d" / "policies.json")


@posix
def test_pty_falla_cerrado_sin_sandbox_salvo_off(tmp_path, monkeypatch):
    from app.agent import sandbox
    from app.code import pty
    monkeypatch.setattr(sandbox, "detect", lambda: sandbox.SandboxInfo("none", False, "none", False, "none", "sin aislamiento (prueba)"))
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "auto")
    with pytest.raises(pty.PtyUnavailable) as e:
        pty.Terminal("t1", tmp_path, "f", isolated=True)
    assert e.value.reason == "sandbox_blocked"
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "off")
    t = pty.Terminal("t2", tmp_path, "f", isolated=True)
    assert t.mode == "normal"
    t.backend.close() if hasattr(t.backend, "close") else None
