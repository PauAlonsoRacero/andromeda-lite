"""P70 — inspector de ejecución y política efectiva."""
import json

from app.agent.sandbox import NONE, SandboxInfo
from app.core import permissions as perm
from app.core.permissions import Approval, Network, Policy
from app.core.runs import inspector
from app.core.runs.store import RunStore

BW = SandboxInfo("bwrap", True, "project", True, "minimal", "x")


def _pol(**kw):
    return Policy(approval=kw.pop("approval", Approval.ASK_ON_RISK), network=kw.pop("network", Network.OFF), **kw)


def test_sandbox_pedido_y_no_disponible_bloquea_exec():
    d = inspector.snapshot(_pol(), sandbox_requested="required", sandbox_info=NONE)
    assert d["sandbox"]["estado"] == "bloqueado" and d["sandbox"]["motivo"] == "sandbox.pedido_no_disponible"
    assert d["capabilities"]["exec"]["estado"] == "bloqueado"
    h = inspector.snapshot(_pol(), sandbox_requested="auto", sandbox_info=NONE)
    assert h["sandbox"]["motivo"] == "sandbox.host_sin_aislamiento"                  # corre en el anfitrión y se dice


def test_herramienta_bloqueada_y_aprobacion_pendiente():
    d = inspector.snapshot(_pol(deny=("run_command",)), sandbox_info=BW, tools=["run_command", "read_file"],
                           pending=[{"tool": "edit_file", "risk": "modify", "args": {"token": "sk-" + "a" * 30}}])
    assert d["tools"]["run_command"]["estado"] == "bloqueado" and d["tools"]["read_file"]["estado"] == "permitido"
    assert d["capabilities"]["network"]["estado"] == "bloqueado"                      # «Sin red»
    assert d["approvals_pending"] == [{"tool": "edit_file", "risk": "modify"}]       # sin argumentos (ni secretos)


def test_desconocido_nunca_es_permitido():
    d = inspector.snapshot(None, sandbox_info=None, tools=["read_file"])
    assert {v["estado"] for v in d["capabilities"].values()} == {"desconocido"}
    assert d["tools"]["read_file"]["estado"] == "desconocido" and d["sandbox"]["estado"] == "desconocido"
    assert d["policy_revision"] is None


def test_cambio_de_modelo_cuenta_y_revision_se_anade_sin_reescribir(tmp_path):
    s = RunStore(tmp_path / "runs.db")
    s.start("r1", project_id=None, kind="chat")
    a = inspector.snapshot(_pol(), run_id="r1", model="m1", account_ref="acct:1", sandbox_info=BW)
    assert s.add_inspection("r1", a) and not s.add_inspection("r1", a)             # sin cambios, no se duplica
    b = inspector.snapshot(_pol(network=Network.ON), run_id="r1", model="m2", account_ref="acct:2", sandbox_info=BW)
    assert a["policy_revision"] != b["policy_revision"]
    assert s.add_inspection("r1", b)
    h = s.inspections("r1")
    assert [x["model"] for x in h] == ["m1", "m2"] and h[0]["capabilities"]["network"]["estado"] == "bloqueado"
    cambios = inspector.diff(h[0], h[1])
    assert any(c.startswith("model:") for c in cambios) and any(c.startswith("network:") for c in cambios)
    assert not s.add_inspection("r1", b, incognito=True) and not s.add_inspection("otro", b)


def test_secretos_fuera_en_error_preview_y_exportacion(tmp_path):
    clave = "sk-" + "Z" * 30
    d = inspector.snapshot(None, policy_error=f"fallo con api_key={clave}", model=f"m {clave}", sandbox_info=BW,
                           budgets={"nota": f"token: {clave}", "thinking": "privado"})
    txt = json.dumps(d)
    assert clave not in txt and "privado" not in txt
    s = RunStore(tmp_path / "runs.db")
    s.start("r", project_id=None, kind="chat")
    s.add_inspection("r", d)
    assert clave not in json.dumps(s.inspections("r"))


def test_reconexion_reconstruye_sin_conceder(monkeypatch):
    st = perm.ApprovalStore()
    st.request("dig", {"tool": "edit_file", "risk": "modify"})
    monkeypatch.setattr(perm, "APPROVALS", st)
    a = inspector.current(run_id="r")
    b = inspector.current(run_id="r")
    assert a["capabilities"] == b["capabilities"] and a["policy_revision"] == b["policy_revision"]
    assert st.pending("dig") is not None and st.consume("dig") is False              # nada aprobado ni consumido


def test_ruta_inspector(tmp_path):
    from fastapi.testclient import TestClient

    from app import create_app
    app = create_app()
    with TestClient(app) as c:
        app.state.run_store = RunStore(tmp_path / "runs.db")
        app.state.run_store.start("rx", project_id=None, kind="chat")
        h = {"Authorization": f"Bearer {app.state.session_token}"}
        r = c.get("/api/runs/rx/inspector", headers=h)
        assert r.status_code == 200 and r.json()["current"]["schema_version"] == 1
        assert c.get("/api/runs/nada/inspector", headers=h).status_code == 404
