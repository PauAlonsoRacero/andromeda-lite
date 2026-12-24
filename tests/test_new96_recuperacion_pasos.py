"""NEW-96: recuperación por paso, idempotencia y reconciliación (fault injection, sin red ni LLM).

Cubre ACEPTAR: fallo antes/después del efecto y del checkpoint · doble worker y lease vencido · muerte en aprobación ·
crash durante cleanup · 429 y retry multiplicativo · cero doble envío con idempotency key del servicio · efecto ambiguo
no se repite · revocación invalida la reanudación."""
import asyncio
import random

import httpx
import pytest

from app.agent.mas_tasks import EffectUncertain, LeaseError, TaskError, TaskRepository, idempotency_key, input_digest
from app.core import retry_policy as rp


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeService:
    """Servicio externo con deduplicación por idempotency key (como Stripe/SES): cuenta envíos REALES."""

    def __init__(self):
        self.sent: dict[str, int] = {}
        self.calls = 0

    def send(self, key: str) -> str:
        self.calls += 1
        if key not in self.sent:
            self.sent[key] = len(self.sent) + 1
        return f"msg-{self.sent[key]}"


@pytest.fixture
def clk():
    return Clock()


@pytest.fixture
def repo(tmp_path, clk):
    r = TaskRepository(tmp_path / "t.db", clock=clk)
    yield r
    r.close()


def _alta(repo, tid="t1", **kw):
    kw.setdefault("input_digest", input_digest({"to": "a@b.c", "body": "hola"}))
    kw.setdefault("policy_revision", "pol-1")
    repo.add_task(tid, "run1", step_id=f"step-{tid}", project="p1", **kw)


def _start(repo, owner="w1"):
    c = repo.claim(owner)
    repo.start(c.task_id, owner, c.fence)
    return c


# ── identidad estable / intento distinto ─────────────────────────────────────────────────────────────────────────
def test_ids_estables_e_intento_distinto(repo, clk):
    _alta(repo)
    c1 = _start(repo)
    t = repo.get("t1")
    assert t["step_id"] == "step-t1" and t["project"] == "p1" and t["policy_revision"] == "pol-1" and len(t["input_digest"]) == 64
    clk.t += 120
    repo.expire_leases()
    repo.reconcile("t1", "not_started")
    c2 = _start(repo, "w2")
    assert c2.attempt_id != c1.attempt_id and c2.fence > c1.fence
    k = idempotency_key("run1", "step-t1", t["input_digest"])
    assert k == idempotency_key("run1", "step-t1", t["input_digest"]) and len(k) == 32     # misma clave en todos los intentos


def test_input_digest_canonico():
    assert input_digest({"a": 1, "b": "é"}) == input_digest({"b": "é", "a": 1})
    assert input_digest({"a": 1}) != input_digest({"a": 2})


# ── journal de intención antes del efecto ────────────────────────────────────────────────────────────────────────
def test_crash_antes_del_efecto_intencion_sin_envio_no_se_reenvia_a_ciegas(repo, clk):
    """Fault injection: se escribe la intención y el proceso muere ANTES de llamar al servicio. Al reanudar no se sabe si
    salió: el efecto no idempotente queda `unknown` y pasa a reconciliación (no se repite solo)."""
    svc = FakeService()
    _alta(repo)
    c = _start(repo)
    d = repo.begin_effect("t1", "w1", c.fence, kind="send_email")
    assert d["action"] == "execute" and repo.effect(d["idem_key"])["state"] == "intent"
    clk.t += 120                                               # muere: lease vence
    assert repo.expire_leases() == ["t1"]
    assert [e["state"] for e in repo.uncertain_effects("t1")] == ["unknown"]
    with pytest.raises(TaskError, match="efectos inciertos"):
        repo.reconcile("t1", "not_started")                   # no se reabre la tarea mientras el efecto sea incierto
    repo.reconcile_effect(d["idem_key"], "not_applied")       # comprobado en el servicio: no llegó
    repo.reconcile("t1", "not_started")
    c2 = _start(repo, "w2")
    d2 = repo.begin_effect("t1", "w2", c2.fence, kind="send_email")
    assert d2["action"] == "execute" and d2["idem_key"] == d["idem_key"]
    svc.send(d2["idem_key"])
    repo.finish_effect("t1", "w2", c2.fence, ok=True, result_ref="msg-1")
    assert svc.calls == 1 and len(svc.sent) == 1


def test_crash_despues_del_efecto_antes_del_checkpoint_cero_doble_envio(repo, clk):
    """El efecto salió y se registró, pero el proceso muere ANTES de `submit` (checkpoint). El segundo intento NO reenvía."""
    svc = FakeService()
    _alta(repo)
    c = _start(repo)
    d = repo.begin_effect("t1", "w1", c.fence, kind="send_email")
    ref = svc.send(d["idem_key"])
    repo.finish_effect("t1", "w1", c.fence, ok=True, result_ref=ref)
    clk.t += 120
    repo.expire_leases()
    assert repo.uncertain_effects("t1") == []                 # el efecto está confirmado: nada incierto
    repo.reconcile("t1", "not_started")
    c2 = _start(repo, "w2")
    d2 = repo.begin_effect("t1", "w2", c2.fence, kind="send_email")
    assert d2 == {"action": "skip", "idem_key": d["idem_key"], "result_ref": "msg-1"}
    assert svc.calls == 1


def test_crash_tras_enviar_sin_registrar_resultado_reconciliacion_con_clave_del_servicio(repo, clk):
    """El efecto salió pero no se llegó a registrar: queda `unknown`; la reconciliación consulta al servicio por la clave y,
    aunque se reenviara, la clave del servicio impide el duplicado."""
    svc = FakeService()
    _alta(repo)
    c = _start(repo)
    d = repo.begin_effect("t1", "w1", c.fence, kind="send_email")
    svc.send(d["idem_key"])                                    # salió… y muere antes de finish_effect
    clk.t += 120
    repo.expire_leases()
    (u,) = repo.uncertain_effects("t1")
    assert u["idem_key"] in svc.sent                          # reconciliación: el servicio lo conoce por la clave
    repo.reconcile_effect(u["idem_key"], "confirmed", result_ref="msg-1")
    repo.reconcile("t1", "not_started")
    c2 = _start(repo, "w2")
    assert repo.begin_effect("t1", "w2", c2.fence, kind="send_email")["action"] == "skip"
    assert svc.calls == 1


def test_efecto_ambiguo_en_vivo_no_se_repite(repo):
    """Un segundo begin_effect sobre una intención sin cerrar (p. ej. timeout tras enviar) NO devuelve execute."""
    _alta(repo)
    c = _start(repo)
    repo.begin_effect("t1", "w1", c.fence, kind="send_email")
    with pytest.raises(EffectUncertain):
        repo.begin_effect("t1", "w1", c.fence, kind="send_email")
    (u,) = repo.uncertain_effects("t1")
    assert u["state"] == "unknown"


def test_lecturas_idempotentes_si_se_reintentan(repo, clk):
    _alta(repo)
    c = _start(repo)
    repo.begin_effect("t1", "w1", c.fence, kind="read", idempotent=True)
    assert repo.begin_effect("t1", "w1", c.fence, kind="read", idempotent=True)["action"] == "execute"


def test_fallo_confirmado_puede_reintentarse(repo):
    _alta(repo)
    c = _start(repo)
    repo.begin_effect("t1", "w1", c.fence, kind="send_email")
    repo.finish_effect("t1", "w1", c.fence, ok=False)         # el servicio respondió «rechazado»: confirmado que no se aplicó
    assert repo.begin_effect("t1", "w1", c.fence, kind="send_email")["action"] == "execute"


# ── doble worker y lease vencido ─────────────────────────────────────────────────────────────────────────────────
def test_doble_worker_token_viejo_no_inicia_efecto(repo, clk):
    _alta(repo)
    c1 = _start(repo, "w1")
    clk.t += 120
    repo.expire_leases()
    repo.reconcile("t1", "not_started")
    c2 = _start(repo, "w2")
    with pytest.raises(LeaseError):
        repo.begin_effect("t1", "w1", c1.fence, kind="send_email")   # el worker zombi no puede empezar efectos
    assert repo.begin_effect("t1", "w2", c2.fence, kind="send_email")["action"] == "execute"


def test_resultado_tardio_del_zombi_se_registra_como_verdad_sin_avanzar_la_tarea(repo, clk):
    """El zombi ya envió: su resultado se anota (evita reenvío) pero no cambia el estado de la tarea (fencing)."""
    _alta(repo)
    c1 = _start(repo, "w1")
    d = repo.begin_effect("t1", "w1", c1.fence, kind="send_email")
    clk.t += 120
    repo.expire_leases()
    repo.finish_effect("t1", "w1", c1.fence, ok=True, result_ref="msg-1")    # llega tarde
    e = repo.effect(d["idem_key"])
    assert e["state"] == "confirmed" and e["late"] is True and repo.get("t1")["status"] == "unknown"
    repo.reconcile("t1", "not_started")                        # ya no hay efectos inciertos
    c2 = _start(repo, "w2")
    assert repo.begin_effect("t1", "w2", c2.fence, kind="send_email")["action"] == "skip"


# ── muerte en aprobación ────────────────────────────────────────────────────────────────────────────────────────
def test_muerte_esperando_aprobacion_no_se_da_por_aprobada(repo, clk):
    _alta(repo)
    c = _start(repo)
    assert repo.approval("t1") is None                         # pidió aprobación y murió sin respuesta
    clk.t += 120
    repo.expire_leases()
    assert repo.uncertain_effects("t1") == []                  # no empezó ningún efecto
    repo.reconcile("t1", "not_started")
    _start(repo, "w2")
    assert repo.approval("t1") is None                         # se vuelve a preguntar
    del c


def test_aprobacion_concedida_sobrevive_a_la_caida_pero_no_a_cambios(tmp_path, clk):
    r = TaskRepository(tmp_path / "a.db", clock=clk)
    _alta(r)
    _start(r)
    r.record_approval("t1", True)
    r.close()
    r2 = TaskRepository(tmp_path / "a.db", clock=clk)          # reinicio del proceso
    assert r2.approval("t1") is True
    r2.set_policy_revision("t1", "pol-2")                      # cambia la política → la aprobación ya no vale
    assert r2.approval("t1") is None
    r2.close()


# ── revocación y reanudación ────────────────────────────────────────────────────────────────────────────────────
def test_revocacion_invalida_reanudacion(repo, clk):
    _alta(repo, base_snapshot="snap-1")
    c = _start(repo)
    assert repo.can_resume("t1", policy_revision="pol-1", base_snapshot="snap-1") == (True, "")
    assert repo.can_resume("t1", policy_revision="pol-2", base_snapshot="snap-1")[0] is False
    assert repo.can_resume("t1", policy_revision="pol-1", base_snapshot="snap-2")[0] is False
    repo.record_approval("t1", True)
    repo.revoke(task_id="t1", reason="permiso retirado")
    ok, why = repo.can_resume("t1", policy_revision="pol-1", base_snapshot="snap-1")
    assert ok is False and "revoc" in why
    assert repo.approval("t1") is None
    with pytest.raises(LeaseError):
        repo.begin_effect("t1", "w1", c.fence, kind="send_email")
    with pytest.raises(TaskError):
        repo.reconcile("t1", "not_started")


def test_revocar_run_entero(repo):
    _alta(repo, "a")
    _alta(repo, "b")
    assert sorted(repo.revoke(run_id="run1", reason="x")) == ["a", "b"]
    assert repo.claim("w") is None


# ── cleanup idempotente ─────────────────────────────────────────────────────────────────────────────────────────
def test_crash_durante_cleanup_se_repite_y_solo_se_completa_una_vez(repo):
    _alta(repo)
    hechos = []

    def limpiar_que_muere():
        hechos.append("parcial")
        raise RuntimeError("crash a mitad")
    with pytest.raises(RuntimeError):
        repo.cleanup("t1", "sandbox", limpiar_que_muere)
    assert repo.cleanup("t1", "sandbox", lambda: hechos.append("ok")) is True
    assert repo.cleanup("t1", "sandbox", lambda: hechos.append("otra")) is False      # ya hecho: no se repite
    assert hechos == ["parcial", "ok"]


# ── retry policy ────────────────────────────────────────────────────────────────────────────────────────────────
def _req():
    return httpx.Request("POST", "https://api.example.com/x")


def _status(code, headers=None):
    return httpx.HTTPStatusError("x", request=_req(), response=httpx.Response(code, headers=headers or {}, request=_req()))


def test_retry_after_segundos_y_fecha():
    assert rp.parse_retry_after("7", now=0) == 7.0
    assert rp.parse_retry_after("Wed, 21 Oct 2015 07:28:10 GMT", now=1445412480.0) == 10.0
    assert rp.parse_retry_after("basura", now=0) is None and rp.parse_retry_after("-3", now=0) is None


def test_clasificacion():
    assert rp.classify(_status(429)) == "rate_limit"
    assert rp.classify(httpx.ConnectError("x")) == "connect"          # no llegó a enviarse
    assert rp.classify(httpx.ReadTimeout("x")) == "timeout"           # pudo llegar: ambiguo
    assert rp.classify(httpx.RemoteProtocolError("x")) == "disconnect"
    assert rp.classify(_status(400)) == "fatal" and rp.classify(ValueError()) == "fatal"


def test_429_respeta_retry_after_con_jitter_y_reintenta_no_idempotente():
    esperas, n = [], {"i": 0}

    async def op():
        n["i"] += 1
        if n["i"] < 3:
            raise _status(429, {"Retry-After": "2"})
        return "ok"

    async def sleep(s):
        esperas.append(s)
    b = rp.Budget(deadline_s=60, max_attempts=10, clock=lambda: 0.0)
    assert asyncio.run(rp.run(op, budget=b, idempotent=False, sleep=sleep, rng=random.Random(1))) == "ok"
    assert len(esperas) == 2 and all(s >= 2.0 for s in esperas)        # 429 = rechazado: seguro reintentar


def test_backoff_exponencial_con_jitter_acotado():
    r = random.Random(3)
    rule = rp.DEFAULT_RULES["timeout"]
    ds = [rp.next_delay(rule, a, None, r) for a in range(8)]
    assert all(0 <= d <= rule.cap for d in ds) and len(set(ds)) > 1


def test_timeout_no_idempotente_es_ambiguo_y_no_se_repite():
    n = {"i": 0}

    async def op():
        n["i"] += 1
        raise httpx.ReadTimeout("x")
    with pytest.raises(rp.AmbiguousEffect):
        asyncio.run(rp.run(op, budget=rp.Budget(60, 10), idempotent=False, sleep=_nosleep))
    assert n["i"] == 1


def test_connect_error_no_idempotente_si_se_reintenta():
    n = {"i": 0}

    async def op():
        n["i"] += 1
        if n["i"] == 1:
            raise httpx.ConnectError("x")
        return 1
    assert asyncio.run(rp.run(op, budget=rp.Budget(60, 10), idempotent=False, sleep=_nosleep)) == 1


async def _nosleep(s):
    return None


def test_retry_multiplicativo_presupuesto_compartido_sdk_y_runtime():
    """SDK (interno) y runtime (externo) reintentan los dos: con presupuesto COMPARTIDO el total no es 3×3=9."""
    n = {"i": 0}
    b = rp.Budget(deadline_s=60, max_attempts=4)

    async def sdk():
        async def http():
            n["i"] += 1
            raise httpx.ReadTimeout("x")
        return await rp.run(http, budget=b, idempotent=True, sleep=_nosleep)

    with pytest.raises(rp.RetryExhausted):
        asyncio.run(rp.run(sdk, budget=b, idempotent=True, sleep=_nosleep))
    assert n["i"] == 3 and b.attempts_left == 0      # 1 intento externo + 3 HTTP = 4 del saldo común (sin presupuesto común: 9)


def test_deadline_global_corta_aunque_queden_intentos():
    t = {"now": 0.0}

    async def op():
        raise _status(429, {"Retry-After": "50"})

    async def sleep(s):
        t["now"] += s
    with pytest.raises(rp.RetryExhausted, match="deadline"):
        asyncio.run(rp.run(op, budget=rp.Budget(30, 10, clock=lambda: t["now"]), idempotent=True, sleep=sleep))
    assert t["now"] == 0.0                                       # no duerme 50 s si el deadline es 30


def test_migracion_aditiva_desde_esquema_anterior(tmp_path):
    import sqlite3
    db = sqlite3.connect(tmp_path / "old.db")
    db.executescript("""CREATE TABLE tasks(id TEXT PRIMARY KEY, run_id TEXT NOT NULL, base_snapshot TEXT, attempt_id TEXT,
      fence_version INTEGER NOT NULL DEFAULT 0, deps TEXT NOT NULL DEFAULT '[]', owned_resources TEXT NOT NULL DEFAULT '[]',
      status TEXT NOT NULL DEFAULT 'pending', lease_owner TEXT, lease_expiry REAL, budget TEXT NOT NULL DEFAULT '{}', result_ref TEXT,
      seq INTEGER, updated REAL);
      INSERT INTO tasks(id,run_id,seq) VALUES('viejo','r',1);""")
    db.commit()
    db.close()
    r = TaskRepository(tmp_path / "old.db")
    t = r.get("viejo")
    assert t["step_id"] == "viejo" and t["revoked"] is False and t["input_digest"] is None
    r.close()
