"""MAS-02: TaskRepository + leases + fencing. Doble reclamo, caída y resultado tardío no duplican la integración (todo secuencial)."""
import threading

import pytest

from app.agent.mas_tasks import LeaseError, TaskError, TaskRepository


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clk():
    return Clock()


@pytest.fixture
def repo(tmp_path, clk):
    r = TaskRepository(tmp_path / "mas.db", clock=clk)
    yield r
    r.close()


def test_doble_reclamo_concurrente_un_solo_propietario(tmp_path):
    a, b = TaskRepository(tmp_path / "m.db", max_active=5), TaskRepository(tmp_path / "m.db", max_active=5)
    a.add_task("t1", "r")
    out, barrera = [], threading.Barrier(2)

    def go(repo, who):
        barrera.wait()
        out.append((who, repo.claim(who)))
    hs = [threading.Thread(target=go, args=(a, "A")), threading.Thread(target=go, args=(b, "B"))]
    [h.start() for h in hs]
    [h.join() for h in hs]
    ganadores = [w for w, c in out if c is not None]
    assert len(ganadores) == 1                                   # exactamente un propietario
    assert a.get("t1")["lease_owner"] == ganadores[0] and a.get("t1")["fence"] == 1


def test_secuencial_un_solo_llm_solo_una_tarea_activa(repo):
    repo.add_task("t1", "r")
    repo.add_task("t2", "r")
    c1 = repo.claim("w1")
    assert c1 and c1.task_id == "t1"
    assert repo.claim("w2") is None                              # max_active=1: un LLM, una tarea a la vez


def test_dependencias_exigen_verified_no_produced(repo):
    repo.add_task("a", "r")
    repo.add_task("b", "r", deps=["a"])
    ca = repo.claim("w")
    repo.start("a", "w", ca.fence)
    repo.submit("a", "w", ca.fence, "ref-a")
    assert repo.get("a")["status"] == "produced"
    assert repo.claim("w") is None                               # produced NO desbloquea a `b`
    with pytest.raises(TaskError, match="propio"):
        repo.verify("a", True, "w")                              # el productor no se verifica a sí mismo
    assert repo.verify("a", True, "rev") == "verified"
    cb = repo.claim("w")
    assert cb and cb.task_id == "b"


def test_resultado_tardio_con_token_viejo_no_duplica_integracion(repo, clk):
    repo.add_task("t", "r")
    c1 = repo.claim("w1", ttl=10)
    repo.start("t", "w1", c1.fence)
    clk.t += 11                                                  # w1 cae: el lease vence
    assert repo.expire_leases() == ["t"] and repo.get("t")["status"] == "unknown"
    assert repo.claim("w2") is None                              # NO se reasigna a ciegas
    assert repo.reconcile("t", "not_started") == "pending"
    c2 = repo.claim("w2")
    assert c2.fence == c1.fence + 1
    with pytest.raises(LeaseError):
        repo.submit("t", "w1", c1.fence, "tarde")                # resultado tardío de w1
    assert [e["kind"] for e in repo.events("t")].count("late_result") == 1       # queda como evidencia, no como resultado
    repo.start("t", "w2", c2.fence)
    repo.submit("t", "w2", c2.fence, "ref-ok")
    repo.verify("t", True, "rev")
    assert repo.integrate("t", c2.fence) is True
    assert repo.integrate("t", c2.fence) is False                # idempotente
    with pytest.raises(LeaseError):
        repo.integrate("t", c1.fence)                            # token viejo
    assert repo.integrations() == ["t"]                          # integrada UNA vez


def test_lease_vencido_rechaza_resultado_aunque_el_token_sea_el_actual(repo, clk):
    repo.add_task("t", "r")
    c = repo.claim("w", ttl=5)
    repo.start("t", "w", c.fence)
    clk.t += 6
    with pytest.raises(LeaseError, match="vencido"):
        repo.submit("t", "w", c.fence, "x")
    repo.heartbeat  # noqa: B018 — API presente


def test_heartbeat_renueva(repo, clk):
    repo.add_task("t", "r")
    c = repo.claim("w", ttl=5)
    repo.start("t", "w", c.fence)
    clk.t += 4
    repo.heartbeat("t", "w", c.fence, ttl=5)
    clk.t += 4
    repo.submit("t", "w", c.fence, "ok")                         # sigue vivo gracias al heartbeat
    assert repo.get("t")["status"] == "produced"


def test_reinicio_conserva_verificadas_y_marca_unknown(tmp_path, clk):
    r1 = TaskRepository(tmp_path / "m.db", clock=clk)
    r1.add_task("a", "r")
    r1.add_task("b", "r")
    ca = r1.claim("w", ttl=10)
    r1.start("a", "w", ca.fence)
    r1.submit("a", "w", ca.fence, "ra")
    r1.verify("a", True, "rev")
    cb = r1.claim("w", ttl=10)
    r1.start("b", "w", cb.fence)
    r1.close()                                                    # «caída» del proceso
    clk.t += 60
    r2 = TaskRepository(tmp_path / "m.db", clock=clk)
    assert r2.get("a")["status"] == "verified"                    # lo verificado sobrevive
    assert r2.expire_leases() == ["b"] and r2.get("b")["status"] == "unknown"
    r2.close()


def test_ownership_recursos_solapados_se_serializan(tmp_path):
    r = TaskRepository(tmp_path / "m.db", max_active=3)
    r.add_task("a", "r", owned_resources=["src/api"])
    r.add_task("b", "r", owned_resources=["src/api/users.py"])   # dentro de lo que posee `a`
    r.add_task("c", "r", owned_resources=["docs"])
    ca = r.claim("w1")
    cc = r.claim("w2")
    assert ca.task_id == "a" and cc.task_id == "c"               # `b` espera: pisaría los recursos de `a`
    assert r.claim("w3") is None


def test_validaciones_basicas(repo):
    repo.add_task("a", "r")
    with pytest.raises(TaskError):
        repo.add_task("a", "r")
    with pytest.raises(TaskError):
        repo.add_task("x", "r", deps=["no-existe"])
    with pytest.raises(TaskError, match="verificado"):
        c = repo.claim("w")
        repo.start("a", "w", c.fence)
        repo.submit("a", "w", c.fence, "r")
        repo.integrate("a", c.fence)                              # produced no se integra
