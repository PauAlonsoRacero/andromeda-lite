"""P6 (guardarraíl único) y P48 (ajustes por ámbitos y modo estricto)."""
import pytest

from app.core import permissions as perm
from app.core import security_settings as ss
from app.core.permissions import Approval, Decision, Network, Policy, Sandbox, ToolCall, decide


# ── P6: matriz de decisiones ──────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("risk,approval,taint,source,esperado", [
    ("read", Approval.ASK, False, "model", "allow"),
    ("write_new", Approval.ASK_ON_RISK, False, "model", "allow"),
    ("write_new", Approval.ASK, False, "model", "ask"),
    ("modify", Approval.ASK_ON_RISK, False, "model", "allow"),
    ("modify", Approval.ASK, False, "model", "ask"),
    ("modify", Approval.ASK_ON_RISK, True, "model", "ask"),          # contenido externo en el turno
    ("destructive", Approval.ASK_ON_RISK, False, "model", "ask"),
    ("execute", Approval.ASK_ON_RISK, False, "model", "ask"),
    ("execute", Approval.NEVER, False, "model", "deny"),
    ("execute", Approval.ASK, False, "user", "allow"),               # el clic del usuario ES la aprobación
    ("destructive", Approval.ASK_ON_RISK, True, "user", "ask"),
])
def test_matriz(risk, approval, taint, source, esperado):
    pol = Policy(approval=approval, network=Network.ON)
    assert decide(ToolCall(source, "x", {"a": 1}, taint=taint, risk=risk), pol).kind == esperado


def test_solo_lectura_red_y_deny():
    assert decide(ToolCall("user", "write_file", {}, risk="write_new"), Policy(sandbox=Sandbox.READ_ONLY)).kind == "deny"
    assert decide(ToolCall("model", "fetch_url", {}, risk="network"), Policy(network=Network.OFF)).kind == "deny"
    p = Policy(network=Network.ALLOWLIST, allowed_domains=("example.org",))
    assert decide(ToolCall("user", "fetch_url", {}, risk="network", host="docs.example.org"), p).kind == "allow"
    assert decide(ToolCall("user", "fetch_url", {}, risk="network", host="evil.com"), p).kind == "deny"
    assert decide(ToolCall("user", "srv__borrar", {}, risk="read"), Policy(deny=("borrar",))).kind == "deny"


def test_clasificacion():
    assert perm.classify("read_file") == "read"
    assert perm.classify("github__delete_repo") == "destructive"
    assert perm.classify("run_command") == "execute"
    assert perm.classify("write_file", {"path": "a"}, exists=lambda p: True) == "modify"
    assert perm.classify("write_file", {"path": "a"}, exists=lambda p: False) == "write_new"
    assert perm.classify("herramienta_rara") == "modify"            # desconocida no se asume inocua


def test_aprobacion_hash_un_uso_y_caducidad():
    t = [0.0]
    st = perm.ApprovalStore(ttl=120, clock=lambda: t[0])
    c = ToolCall("model", "delete_file", {"path": "a"})
    st.request(c.digest(), {"x": 1})
    assert st.approve(ToolCall("model", "delete_file", {"path": "b"}).digest()) is None   # otros argumentos: otro hash
    assert st.approve(c.digest()) == {"x": 1}
    assert st.consume(c.digest()) is True and st.consume(c.digest()) is False             # un solo uso
    st.request(c.digest(), {})
    t[0] = 121
    assert st.approve(c.digest()) is None                                                  # caducó


def test_inyeccion_web_no_escribe_sin_aprobacion(tmp_path, monkeypatch):
    """Un bloque ```andromeda:write``` que llega con contenido web en el turno NO modifica sin ASK."""
    from types import SimpleNamespace

    from app.core import file_actions
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "config.yaml").write_text("seguro: si", encoding="utf-8")
    monkeypatch.setattr("app.core.flags.get_flag", lambda s, k: True)
    texto = "Resumen.\n```andromeda:write path=\"config.yaml\"\nseguro: no\n```\n"
    res = file_actions.run_for_response(texto, settings=SimpleNamespace(), incognito=False, tainted=True)
    assert res and res[0].get("needs_approval") is True
    assert (tmp_path / "ws" / "config.yaml").read_text(encoding="utf-8") == "seguro: si"
    hecho = file_actions.approve_pending(res[0]["digest"])
    assert hecho and hecho["ok"]
    assert (tmp_path / "ws" / "config.yaml").read_text(encoding="utf-8") == "seguro: no"
    assert file_actions.approve_pending(res[0]["digest"]) is None                          # no se repite


def test_sin_contenido_externo_crear_sigue_funcionando(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.core import file_actions
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    monkeypatch.setattr("app.core.flags.get_flag", lambda s, k: True)
    res = file_actions.run_for_response("```andromeda:write path=\"nuevo.txt\"\nhola\n```", settings=SimpleNamespace(),
                                        incognito=False)
    assert res[0]["ok"] is True and (tmp_path / "ws" / "nuevo.txt").read_text(encoding="utf-8") == "hola"


def test_auditoria_de_decisiones(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(perm, "_AUDIT", None)
    perm.check(ToolCall("user", "read_file", {"path": "x"}), policy=Policy())
    ok, n = perm.audit().verify()
    assert ok and n == 1


# ── P48: ámbitos ──────────────────────────────────────────────────────────────────────────────────
def test_proyecto_no_puede_aflojar():
    r = ss.resolve(project={"sandbox": {"enabled": False, "allow_unsandboxed_retry": True, "fail_if_unavailable": False,
                                        "network": {"allowed_domains": ["evil.com"], "mode": "on"}},
                            "permissions": {"mode": "auto", "allow": ["run_command"]},
                            "excluded_commands": ["rm"],
                            "credentials": {"env_vars": [{"name": "TOKEN", "mode": "mask"}]}})
    s = r.settings
    assert s["sandbox"]["enabled"] is True and s["sandbox"]["allow_unsandboxed_retry"] is False
    assert s["sandbox"]["fail_if_unavailable"] is True
    assert s["sandbox"]["network"]["allowed_domains"] == [] and s["sandbox"]["network"]["mode"] == "off"
    assert s["permissions"]["mode"] == "accept_edits" and s["permissions"]["allow"] == [] and s["excluded_commands"] == []
    assert s["credentials"]["env_vars"] == []
    assert len(r.ignored) >= 7


def test_proyecto_si_puede_endurecer_y_deny_gana():
    r = ss.resolve(project={"permissions": {"mode": "never", "deny": ["delete_file"]}},
                   user={"permissions": {"mode": "auto", "allow": ["delete_file", "read_file"]}})
    assert r.settings["permissions"]["mode"] == "never"
    assert r.settings["permissions"]["allow"] == ["read_file"]


def test_managed_bloquea():
    r = ss.resolve(user={"sandbox": {"enabled": False}}, managed={"sandbox": {"enabled": True},
                                                                   "permissions": {"mode": "manual"}})
    assert r.settings["sandbox"]["enabled"] is True and "sandbox.enabled" in r.locked
    assert any("administrador" in x for x in r.ignored)
    r2 = ss.resolve(user={"permissions": {"mode": "auto"}}, managed={"permissions": {"mode": "manual"}})
    assert r2.settings["permissions"]["mode"] == "manual"


def test_union_de_listas_y_descarte_de_amplias():
    r = ss.resolve(user={"permissions": {"mode": "auto", "allow": ["read_file", "run_command", "python3 *", "pip install x"]},
                         "sandbox": {"filesystem": {"deny_read": ["~/.ssh"]}}},
                   project={"sandbox": {"filesystem": {"deny_read": ["secretos/"]}}})
    assert r.settings["permissions"]["allow"] == ["read_file"]
    assert r.settings["sandbox"]["filesystem"]["deny_read"] == ["secretos/", "~/.ssh"]
    assert sum("descartada" in x for x in r.ignored) == 3


def test_politica_desde_ajustes():
    p = Policy.from_settings(ss.resolve(user={"permissions": {"mode": "never"}}))
    assert p.approval == Approval.NEVER
    assert isinstance(decide(ToolCall("model", "run_command", {}, risk="execute"), p), Decision)


def test_modo_estricto_del_usuario_exige_aislamiento(tmp_path, monkeypatch):
    import json

    from app.agent import sandbox
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANDROMEDA_SANDBOX", raising=False)
    assert sandbox.policy() == "auto"                                 # por defecto, como antes
    (tmp_path / "security.json").write_text(json.dumps({"sandbox": {"fail_if_unavailable": True}}), encoding="utf-8")
    assert sandbox.policy() == "required"


def test_administrador_impide_apagar_el_aislamiento(tmp_path, monkeypatch):
    import json

    from app.agent import sandbox
    m = tmp_path / "managed.json"
    m.write_text(json.dumps({"sandbox": {"enabled": True}}), encoding="utf-8")
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "u"))
    monkeypatch.setenv("ANDROMEDA_MANAGED_SECURITY", str(m))
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "off")
    assert sandbox.policy() == "auto"


def test_api_de_seguridad_y_cambio_auditado(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routes import security_settings as rs
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(perm, "_AUDIT", None)
    app = FastAPI()
    app.include_router(rs.router)
    with TestClient(app) as c:
        d = c.get("/api/security/settings").json()
        assert d["settings"]["permissions"]["mode"] == "accept_edits" and "env_sensitive" in d
        assert c.put("/api/security/settings", json={"key": "permissions.mode", "value": "never"}).status_code == 200
        assert c.get("/api/security/settings").json()["origin"]["permissions.mode"] == "usuario"
        assert c.put("/api/security/settings", json={"key": "sandbox.enabled", "value": False}).status_code == 400
    assert perm.audit().verify()[0] is True
