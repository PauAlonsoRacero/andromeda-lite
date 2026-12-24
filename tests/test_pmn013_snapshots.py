"""PMN-013 — snapshots de contexto, actualización explícita y revocación por cambio de seguridad (dobles; sin modelo)."""
import json

import pytest

from app.agent.mas_tasks import TaskRepository, approval_args_hash
from app.agent.permissions import PermissionEngine
from app.agent.policy import PolicyStore
from app.agent.registry import build_registry
from app.core.coordinator import security_gate, snapshots
from app.core.coordinator.coordinator import Coordinator, CoordinatorError, NotHuman
from app.core.coordinator.store import CoordinatorStore
from app.core.runs.store import RunStore
from app.core.workspace import Workspace

PID = "proj-0001-abcdef"


class Ctx:
    """Contexto simulado que cambia entre llamadas."""
    def __init__(self, data_dir=None):
        self.sha, self.fp, self.dd = "aa", "sec1", data_dir

    def _fp(self):
        if self.dd is None:
            return self.fp
        from app.agent.instructions import security_fingerprint
        return security_fingerprint(self.dd)                                       # la huella REAL de policies.json + trust.json

    def __call__(self, pid):
        return {"contract_version": 1, "project_id": pid, "project_revision": 1, "hash": f"{self.sha}-{self._fp()}", "security_fingerprint": self._fp(),
                "sections": [{"layer": "project_instructions", "source": "project.json", "sha": self.sha, "included": True, "truncated": False, "tokens": 3},
                             {"layer": "workspace_file", "source": "AGENTS.md", "sha": "ff", "included": True, "truncated": False, "tokens": 2}]}


@pytest.fixture
def env(tmp_path):
    ctx = Ctx(tmp_path)
    repo, store, rs = TaskRepository(tmp_path / "t.db"), CoordinatorStore(tmp_path / "c.db"), RunStore(tmp_path / "r.db")
    c = Coordinator(store, repo, rs, snapshot_fn=ctx, data_dir=tmp_path)
    c.enable(PID)
    r = c.submit(PID, "Crea el informe A del trimestre")
    t = c.accept_proposal(r["task_id"], approved_by="human", via="ui")
    yield c, repo, rs, ctx, t, tmp_path
    repo.close(); store.close(); rs.close()


# ── caracterización de lo existente ────────────────────────────────────────────────────────────────
def test_caracteriza_cambiar_el_payload_cambia_la_huella_y_la_aprobacion(tmp_path):
    rs = RunStore(tmp_path / "r.db")
    rs.start("r", project_id=PID, kind="agent")
    h1, h2 = approval_args_hash("send_email", {"to": "a@x.com"}), approval_args_hash("send_email", {"to": "b@x.com"})
    assert h1 != h2
    rs.request_approval("r", "ap", tool="send_email", args_hash=h1, ttl=600)
    assert rs.decide_approval("r", "ap", True, args_hash=h1)["state"] == "approved"
    assert rs.claim_approved("r", "ap", h2)["reason"] == "mismatch"          # otra acción: no vale la aprobación
    rs.close()


def test_caracteriza_aprobacion_del_repo_ligada_a_la_politica(tmp_path):
    repo = TaskRepository(tmp_path / "t.db")
    repo.add_task("a", "r", policy_revision="p1")
    repo.record_approval("a", True)
    assert repo.approval("a") is True
    repo.set_policy_revision("a", "p2")
    assert repo.approval("a") is None
    repo.close()


# ── PMN-013 ────────────────────────────────────────────────────────────────────────────────────────
def test_misma_snapshot_es_reproducible_y_sin_texto(env):
    c, repo, rs, ctx, t, _ = env
    assert t["snapshot"] == c.store.task_get(t["id"])["snapshot"]
    d = snapshots.context_delta(c, t["id"])
    assert d["stale"] is False and d["diff"]["same"]
    assert "Crea" not in json.dumps(t["snapshot"])


def test_cambio_de_instrucciones_no_reescribe_la_tarea_viva_y_se_actualiza_explicitamente(env):
    c, repo, rs, ctx, t, _ = env
    ctx.sha = "bb"
    d = snapshots.context_delta(c, t["id"])
    assert d["stale"] and d["diff"]["changed"][0]["layer"] == "project_instructions" and not d["diff"]["security_changed"]
    assert c.store.task_get(t["id"])["snapshot"]["hash"] == t["snapshot"]["hash"]  # la tarea sigue con su snapshot
    with pytest.raises(NotHuman):
        snapshots.apply_update(c, t["id"], approved_by="agent", via="tool")
    r = snapshots.apply_update(c, t["id"], approved_by="human", via="ui")
    assert r["applied"] and "project_instructions" in r["message"] and "no permisos" in r["message"]
    assert c.store.task_get(t["id"])["snapshot"]["hash"].startswith("bb-")
    assert c.store.messages(t["id"])[-1]["kind"] == "context_update"
    assert snapshots.apply_update(c, t["id"], approved_by="human", via="ui")["applied"] is False   # idempotente


def test_actualizar_solo_en_punto_seguro(env):
    c, repo, rs, ctx, t, _ = env
    cl = c.dispatch(PID); repo.start(t["id"], "coordinator", cl.fence)
    ctx.sha = "cc"
    r = snapshots.apply_update(c, t["id"], approved_by="human", via="ui")
    assert r["applied"] is False and "paso" in r["reason"]
    assert snapshots.apply_update(c, t["id"], approved_by="human", via="ui", at_boundary=True)["applied"]
    repo.begin_effect(t["id"], "coordinator", cl.fence, kind="email")
    repo.mark_effect_unknown(t["id"], "coordinator", cl.fence)
    ctx.sha = "dd"
    assert "incierto" in snapshots.apply_update(c, t["id"], approved_by="human", via="ui", at_boundary=True)["reason"]


def test_permiso_revocado_bloquea_al_worker_vivo(env):
    c, repo, rs, ctx, t, _ = env
    cl = c.dispatch(PID); repo.start(t["id"], "coordinator", cl.fence)
    c.bind_job(t["id"], "job-1"); rs.start("job-1", project_id=PID, kind="agent")
    rs.request_approval("job-1", "ap", tool="write_file", args_hash="h", ttl=600)
    rs.decide_approval("job-1", "ap", True, args_hash="h")
    repo.record_approval(t["id"], True)
    assert repo.approval(t["id"]) is True
    assert snapshots.enforce_security(c, t["id"], data_dir=c.data_dir)["changed"] is False     # sin cambios: nada
    (c.data_dir / "policies.json").write_text('{"x": 1}')                          # cambio real de seguridad
    out = snapshots.enforce_security(c, t["id"], data_dir=c.data_dir)
    assert out["changed"] and out["approvals_invalidated"] == 1
    assert repo.approval(t["id"]) is None                                          # aprobación vieja sin valor
    assert rs.claim_approved("job-1", "ap", "h")["ok"] is False                    # la acción futura ya no tiene aprobación
    assert snapshots.enforce_security(c, t["id"], data_dir=c.data_dir)["changed"] is False   # idempotente


def test_guard_relee_politica_vigente_y_deniega_si_no_puede(tmp_path):
    root = tmp_path / "ws"; root.mkdir()
    ws = Workspace(root=root)
    ps = PolicyStore(tmp_path / "policies.json")
    eng = PermissionEngine(build_registry(run_command=True, patch=True), ws, mode="accept_edits", policy=ps.get(ws.root))
    security_gate.guard(eng, tmp_path, ws.root)
    antes = eng.decide("write_file", {"path": "a.txt", "content": "x"})
    assert antes.action != "deny"
    ps.put(ws.root, {"tools": {"deny": ["write_file"]}})                           # más restrictiva con el worker vivo
    despues = eng.decide("write_file", {"path": "a.txt", "content": "x"})
    assert despues.action == "deny" and eng.security_reloads == 1
    assert security_gate.guard(eng, tmp_path, ws.root) is eng and eng.security_reloads == 1   # una sola instalación
    # no se puede releer → deniega
    eng2 = PermissionEngine(build_registry(run_command=True, patch=True), ws, mode="accept_edits")
    def malo():
        raise RuntimeError("x")
    security_gate.guard(eng2, tmp_path / "otro", ws.root, loader=malo)
    (tmp_path / "otro").mkdir(); (tmp_path / "otro" / "trust.json").write_text("{}")
    assert eng2.decide("write_file", {"path": "a.txt", "content": "x"}).action == "deny"


def test_run_guarda_hash_del_snapshot_con_el_que_arranco(env):
    c, repo, rs, ctx, t, _ = env
    rs.start("job-9", project_id=PID, kind="agent")
    rs.checkpoint("job-9", 1, {"resume_request": {"model": "m"}})
    snap = security_gate.record_run_snapshot(rs, "job-9", PID, snapshot_fn=ctx)
    h = snap["hash"]
    assert h.startswith("aa-")
    ev = [e for e in rs.events("job-9") if e["payload"].get("phase") == "context_snapshot"]
    assert ev and h in ev[0]["payload"]["detail"]
    cp = rs.last_checkpoint("job-9")
    assert cp["context_snapshot"]["hash"] == h and cp["resume_request"] == {"model": "m"}      # no pisa el resto
    assert security_gate.record_run_snapshot(None, "x", PID) is None


def test_resumen_de_retorno_sin_transcript_y_como_dato(env):
    from app.core.runs.events import RunEvent
    c, repo, rs, ctx, t, _ = env
    cl = c.dispatch(PID); repo.start(t["id"], "coordinator", cl.fence)
    c.bind_job(t["id"], "job-5"); rs.start("job-5", project_id=PID, kind="agent")
    rs.record(RunEvent("job-5", 1, "tool.finished", {"call_id": "c", "tool": "x", "ok": False}, None))
    rs.record(RunEvent("job-5", 2, "artifact.ready", {"artifact_id": "a1", "kind": "doc", "path": "informe.md"}, None))
    repo.submit(t["id"], "coordinator", cl.fence, "informe.md")
    s = snapshots.return_summary(c, t["id"])
    assert s["produced"] and not s["verified"] and not s["accepted"] and s["untrusted"] is True
    assert s["artifacts"][0]["path"] == "informe.md" and "alguna herramienta falló" in s["limits"]
    assert "message" not in json.dumps(s) and "reasoning" not in json.dumps(s)
