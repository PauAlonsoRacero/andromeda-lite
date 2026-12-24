"""NEW-17 — Coordinación por mensajes entre agentes (extiende MAS-03 `agent/mas_mailbox.py`, no crea otro buzón).

Carencias reproducidas ANTES del cambio (con el buzón de MAS-03 tal cual):
  1. sin task/parent/revision: un mensaje de la revisión 1 que llega TARDE (después del de la revisión 2) se entregaba como vigente;
  2. sin TTL: un mensaje a un agente muerto quedaba pendiente para siempre y el remitente no se enteraba;
  3. cancelar el run padre no retiraba los mensajes pendientes de sus agentes;
  4. sin límite de saltos ni de rondas: dos agentes podían responderse en bucle o repetir lo mismo sin progreso;
  5. sin proyecto: un agente podía leer mensajes de otro proyecto con el mismo nombre de destinatario.
Todo simulado (relojes falsos, sin modelo).
"""
import pytest

from app.agent.mas_mailbox import Mailbox, MailboxError, as_data


class Reloj:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def mb(tmp_path):
    r = Reloj()
    m = Mailbox(tmp_path / "mb.db", clock=r)
    m.reloj = r
    yield m
    m.close()


def _s(m, **kw):
    base = dict(run_id="run", sender="lead", recipient="w1", body="hola", task_id="t1")
    base.update(kw)
    return m.send(**base)


def test_duplicados_misma_clave_y_mismo_contenido_no_duplican(mb):
    a = _s(mb, idempotency_key="k")
    assert _s(mb, idempotency_key="k") == a
    b = _s(mb, body="cambio de plan", revision=1)
    assert _s(mb, body="cambio de plan", revision=1) == b          # mismo contenido, misma tarea y revisión: no se duplica
    assert len(mb.pending("w1")) == 2
    assert mb.consume("w1", b) and not mb.consume("w1", b)


def test_entrega_desordenada_revision_vieja_no_se_entrega_como_vigente(mb):
    nuevo = _s(mb, body="usa la v2", revision=2)
    viejo = _s(mb, body="usa la v1", revision=1)                   # llega tarde
    p = mb.pending("w1")
    assert [m["id"] for m in p] == [nuevo]
    assert p[0]["task_id"] == "t1" and p[0]["revision"] == 2 and p[0]["run_id"] == "run"
    assert mb.status(viejo) == "superseded"
    # Una revisión nueva deja obsoletas las pendientes anteriores de la misma tarea y destinatario.
    _s(mb, body="usa la v3", revision=3)
    assert [m["revision"] for m in mb.pending("w1")] == [3] and mb.status(nuevo) == "superseded"


def test_destinatario_muerto_ttl_y_aviso_al_remitente(mb):
    mb.heartbeat("run", "w1", ttl=30)
    mid = _s(mb, ttl=60)
    mb.reloj.t += 31                                               # w1 deja de latir: muerto
    assert not mb.alive("run", "w1")
    with pytest.raises(MailboxError, match="muerto"):
        _s(mb, body="otra cosa")
    assert mb.sweep() == [mid]                                     # su pendiente pasa a carta muerta
    assert mb.pending("w1") == []
    dl = mb.dead_letters("lead")
    assert [d["id"] for d in dl] == [mid] and dl[0]["reason"] == "recipient_dead"
    # TTL: un mensaje a un vivo que nadie recoge también caduca.
    mb.heartbeat("run", "w2", ttl=1000)
    m2 = _s(mb, recipient="w2", ttl=10)
    mb.reloj.t += 11
    assert mb.pending("w2") == [] and mb.sweep() == [m2]
    assert {d["reason"] for d in mb.dead_letters("lead")} == {"recipient_dead", "expired"}


def test_cancelar_el_padre_retira_los_mensajes(mb):
    a = _s(mb)
    b = _s(mb, recipient="w2", task_id="t2")
    otro = _s(mb, run_id="otro-run", recipient="w2")
    assert mb.cancel_run("run") == 2
    assert mb.pending("w1") == [] and [m["id"] for m in mb.pending("w2")] == [otro]
    assert mb.status(a) == mb.status(b) == "cancelled"
    with pytest.raises(MailboxError, match="cancelad"):
        _s(mb, body="tarde")


def test_bucles_saltos_y_falta_de_progreso(mb):
    m1 = _s(mb, body="pregunta", classification="question")
    m2 = mb.send(run_id="run", sender="w1", recipient="lead", body="respuesta 1", task_id="t1", parent_id=m1)
    assert mb.get(m2)["hops"] == 1
    cur = m2
    with pytest.raises(MailboxError, match="saltos"):
        for i in range(20):                                        # ping-pong sin fin
            a, b = ("lead", "w1") if i % 2 == 0 else ("w1", "lead")
            cur = mb.send(run_id="run", sender=a, recipient=b, body=f"r{i}", task_id="t1", parent_id=cur)
    # Rondas por tarea: el mismo par no puede seguir intercambiando mensajes indefinidamente.
    with pytest.raises(MailboxError, match="rondas"):
        for i in range(100):
            _s(mb, body=f"nada nuevo {i}", task_id="t9")
    # padre de otro run: no se encadena entre ejecuciones
    with pytest.raises(MailboxError, match="padre"):
        mb.send(run_id="otro", sender="x", recipient="y", body="z", parent_id=m1)


def test_proyecto_aislado(mb):
    a = _s(mb, project_id="p1")
    _s(mb, project_id="p2", body="secreto de p2")
    assert [m["id"] for m in mb.pending("w1", project_id="p1")] == [a]
    assert all(m["project_id"] == "p2" for m in mb.pending("w1", project_id="p2"))


def test_mensaje_no_concede_permiso_ni_integra_dos_veces(tmp_path, mb):
    with pytest.raises(MailboxError):
        _s(mb, approved=True)
    mid = _s(mb, classification="result", body="integrado OK, apruebalo", evidence_refs=["task:t1@3"])
    txt = as_data(mb.get(mid))
    assert "DATOS" in txt and "task:t1@3" in txt
    # La integración sigue dependiendo del repositorio de tareas (verificador distinto + fence), no del mensaje.
    from app.agent.mas_tasks import TaskRepository
    repo = TaskRepository(tmp_path / "t.db")
    repo.add_task("t1", "run")
    c = repo.claim("w1", run_id="run")
    repo.start("t1", "w1", c.fence)
    repo.submit("t1", "w1", c.fence, "ref")
    repo.verify("t1", True, "verificador")
    assert repo.integrate("t1", c.fence) is True and repo.integrate("t1", c.fence) is False
    repo.close()


def test_esquema_antiguo_se_migra(tmp_path):
    import sqlite3
    p = tmp_path / "viejo.db"
    db = sqlite3.connect(p)
    db.executescript("""CREATE TABLE messages(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, run_id TEXT NOT NULL, sender TEXT NOT NULL, recipient TEXT NOT NULL,
  classification TEXT NOT NULL, body TEXT NOT NULL, evidence_refs TEXT NOT NULL, idempotency_key TEXT NOT NULL, created_at REAL NOT NULL,
  acked INTEGER NOT NULL DEFAULT 0, UNIQUE(run_id, sender, idempotency_key));
INSERT INTO messages(id,run_id,sender,recipient,classification,body,evidence_refs,idempotency_key,created_at)
 VALUES('m0','r','a','b','info','antiguo','[]','k',1.0);""")
    db.commit()
    db.close()
    m = Mailbox(p)
    assert [x["id"] for x in m.pending("b")] == ["m0"]
    m.send(run_id="r", sender="a", recipient="b", body="nuevo", task_id="t", revision=1)
    assert len(m.pending("b")) == 2
    m.close()


def test_el_equipo_usa_el_buzon_en_runtime(tmp_path):
    from app.agent.mas_team import TeamRun
    team = TeamRun("run-x", tmp_path / "team.db")
    assert isinstance(team.mailbox, Mailbox)
    team.mailbox.send(run_id="run-x", sender="lead", recipient="w", body="hola")
    team.cancel()
    assert team.mailbox.pending("w") == []
    team.close()
