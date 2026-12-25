"""AND-07 / AND-57 / AND-88 (parte mínima cableada): operation_key + ledger en el bucle, reintentos de lecturas, plazo por herramienta."""
import asyncio
import random
import time
from pathlib import Path

import httpx
import pytest

from app.agent.loop import AgentLoop, ModelReply
from app.agent.mas_tasks import TaskRepository
from app.agent.tools import Tool, ToolContext, ToolRegistry
from app.core import retry_policy as rp
from app.core.workspace import Workspace

OBJ = {"type": "object", "properties": {"x": {"type": "string"}}}


def run(c):
    return asyncio.run(c)


def call(name, **a):
    return ModelReply("", [{"name": name, "arguments": a}])


def _loop(tmp_path: Path, chat, reg, **kw):
    kw.setdefault("run_id", "run-1")
    return AgentLoop(reg, chat, ToolContext(Workspace(root=tmp_path, versions=False)), tool_mode="native", **kw)


def _script(*replies):
    it = iter(replies)

    async def chat(msgs, opts):
        return next(it)
    return chat


def _results(loop):
    return [e for e in loop.events if e["type"] == "tool"]


# ── AND-07: ledger de efectos en el bucle ─────────────────────────────────────────────────────────────────────────
def test_ledger_apagado_a_mano_no_cambia_nada(tmp_path, monkeypatch):
    """24-dic: el diario va encendido (tests/test_effect_journal_24dic.py); con 0 el bucle hace lo de antes."""
    monkeypatch.setenv("ANDROMEDA_EFFECT_LEDGER", "0")
    n = []
    reg = ToolRegistry()
    reg.register(Tool("envia", "d", OBJ, lambda c, a: (n.append(1), "ok")[1]))
    lp = _loop(tmp_path, _script(call("envia", x="a"), call("envia", x="a"), ModelReply("fin")), reg, max_rounds=6)
    run(lp.run([{"role": "user", "content": "x"}]))
    assert len(n) >= 1 and "effect_journal" not in lp.ctx.extra


def test_caida_tras_envio_no_repite_y_queda_unknown(tmp_path, monkeypatch):
    """El proceso muere tras enviar (intención escrita, sin resultado): el run reanudado NO lo repite a ciegas."""
    monkeypatch.setenv("ANDROMEDA_EFFECT_LEDGER", "1")
    repo = TaskRepository(tmp_path / "e.db", max_active=1000)
    sent = []

    def envia(c, a):
        sent.append(a["x"])
        return "enviado"
    reg = ToolRegistry()
    reg.register(Tool("envia", "d", OBJ, envia))
    # proceso 1: simula la caída justo tras el envío (el efecto salió, el resultado no se registró)
    from app.agent.effect_journal import ToolEffectJournal
    j1 = ToolEffectJournal(repo, "run-1")
    act, _h = j1.begin("envia", {"x": "hola"})
    assert act == "execute"
    sent.append("hola")                                           # el envío real ocurrió; nadie llamó a confirm()
    # proceso 2 (reanudación del mismo run): el modelo pide la misma operación
    lp = _loop(tmp_path, _script(call("envia", x="hola"), ModelReply("fin")), reg)
    lp.effect_repo = repo
    run(lp.run([{"role": "user", "content": "x"}]))
    ev = _results(lp)[0]
    assert not ev["ok"] and "INCIERTO" in ev["result"] and sent == ["hola"]          # no se repitió
    unc = repo.uncertain_effects()
    assert len(unc) == 1 and unc[0]["state"] == "unknown"
    assert repo.reconcile_effect(unc[0]["idem_key"], "not_applied") == "not_applied"   # conciliar desbloquea


def test_exito_confirma_y_misma_operacion_en_reanudacion_no_se_repite(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_EFFECT_LEDGER", "1")
    repo = TaskRepository(tmp_path / "e.db", max_active=1000)
    sent = []
    reg = ToolRegistry()
    reg.register(Tool("envia", "d", OBJ, lambda c, a: (sent.append(1), "ok")[1]))
    lp = _loop(tmp_path, _script(call("envia", x="a"), ModelReply("fin")), reg)
    lp.effect_repo = repo
    run(lp.run([{"role": "user", "content": "x"}]))
    assert sent == [1] and _results(lp)[0]["ok"]
    lp2 = _loop(tmp_path, _script(call("envia", x="a"), ModelReply("fin")), reg)      # reanudación: mismo run y misma operación
    lp2.effect_repo = repo
    run(lp2.run([{"role": "user", "content": "x"}]))
    assert sent == [1] and "no se repite" in _results(lp2)[0]["result"]


def test_timeout_de_escritura_queda_unknown_y_no_se_reintenta(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_EFFECT_LEDGER", "1")
    monkeypatch.setenv("ANDROMEDA_TOOL_RETRY", "1")
    repo = TaskRepository(tmp_path / "e.db", max_active=1000)
    veces = []

    def lenta(c, a):
        veces.append(1)
        time.sleep(0.4)
        return "ok"
    reg = ToolRegistry()
    reg.register(Tool("escribe", "d", OBJ, lenta, timeout=0.1))
    lp = _loop(tmp_path, _script(call("escribe", x="a"), call("escribe", x="a"), ModelReply("fin")), reg, max_rounds=6)
    lp.effect_repo = repo
    run(lp.run([{"role": "user", "content": "x"}]))
    evs = _results(lp)
    assert "superó el límite" in evs[0]["result"] and "unknown" in evs[0]["result"]
    assert "INCIERTO" in evs[1]["result"] and len(veces) == 1                      # ni el bucle ni retry_policy lo repiten
    assert repo.uncertain_effects()[0]["state"] == "unknown"


# ── AND-88: plazo por herramienta ─────────────────────────────────────────────────────────────────────────────────
def test_dos_herramientas_con_timeouts_distintos_se_cortan_cada_una_a_su_plazo(tmp_path, monkeypatch):
    monkeypatch.delenv("ANDROMEDA_EFFECT_LEDGER", raising=False)
    monkeypatch.delenv("ANDROMEDA_TOOL_RETRY", raising=False)
    reg = ToolRegistry()
    reg.register(Tool("corta", "d", OBJ, lambda c, a: (time.sleep(0.5), "ok")[1], read_only=True, timeout=0.1))
    reg.register(Tool("larga", "d", OBJ, lambda c, a: (time.sleep(0.3), "hecho")[1], read_only=True, timeout=2.0))
    lp = _loop(tmp_path, _script(call("corta"), call("larga"), ModelReply("fin")), reg, tool_timeout=0.05)
    run(lp.run([{"role": "user", "content": "x"}]))
    a, b = _results(lp)
    assert not a["ok"] and "0.1 s" in a["result"]
    assert b["ok"]                                                              # el plazo global de 0.05 s no se le aplicó


def test_sin_timeout_declarado_usa_el_del_bucle(tmp_path):
    t = Tool("x", "d", OBJ, lambda c, a: "ok")
    assert t.timeout is None
    lp = _loop(tmp_path, _script(ModelReply("fin")), ToolRegistry(), tool_timeout=7)
    assert lp._timeout_for(t) == 7.0


# ── AND-57: reintentos de lecturas, 401, 429, cancelación ──────────────────────────────────────────────────────────
def _status(code, headers=None):
    req = httpx.Request("GET", "http://x")
    return httpx.HTTPStatusError("e", request=req, response=httpx.Response(code, headers=headers or {}, request=req))


def test_401_sin_tormenta_y_abre_breaker_del_endpoint():
    n = []

    async def op():
        n.append(1)
        raise _status(401)
    brk = rp.CircuitBreaker(threshold=3, cooldown=30, clock=lambda: 0.0)
    bud = rp.Budget(60, 5)
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(rp.run(op, budget=bud, idempotent=True, breaker=brk, endpoint="api-a"))
    assert len(n) == 1 and rp.classify(_status(401)) == "auth"
    with pytest.raises(rp.CircuitOpen):                                          # el mismo endpoint ya no se llama
        asyncio.run(rp.run(op, budget=rp.Budget(60, 5), idempotent=True, breaker=brk, endpoint="api-a"))
    assert len(n) == 1
    ok = []

    async def op_b():
        ok.append(1)
        return "b"
    assert asyncio.run(rp.run(op_b, budget=rp.Budget(60, 5), idempotent=True, breaker=brk, endpoint="api-b")) == "b"   # por endpoint, no global


def test_breaker_half_open_tras_cooldown():
    t = [0.0]
    brk = rp.CircuitBreaker(threshold=2, cooldown=10, clock=lambda: t[0])
    brk.failure("e")
    brk.failure("e")
    assert not brk.allow("e")
    t[0] = 11.0
    assert brk.allow("e") and not brk.allow("e")                                  # una sola llamada de prueba
    brk.success("e")
    assert brk.allow("e")


def test_429_respeta_la_espera_en_lecturas_del_bucle_via_retry_policy():
    esperas = []
    n = []

    async def op():
        n.append(1)
        if len(n) == 1:
            raise _status(429, {"retry-after": "7"})
        return "ok"

    async def sleep(d):
        esperas.append(d)
    r = asyncio.run(rp.run(op, budget=rp.Budget(60, 3), idempotent=True, sleep=sleep, rng=random.Random(1)))
    assert r == "ok" and esperas and esperas[0] >= 7.0


def test_cancelar_interrumpe_el_backoff():
    from app.agent.loop_support import CancelFlag, Cancelled, cancellable
    flag = CancelFlag()
    n = []

    async def op():
        n.append(1)
        raise _status(429, {"retry-after": "30"})

    async def main():
        asyncio.get_running_loop().call_later(0.1, flag.set)
        t0 = time.monotonic()
        with pytest.raises(Cancelled):
            await rp.run(op, budget=rp.Budget(120, 3), idempotent=True, sleep=lambda d: cancellable(asyncio.sleep(d), flag))
        return time.monotonic() - t0
    assert asyncio.run(main()) < 3 and len(n) == 1


def test_lectura_en_el_bucle_se_reintenta_tras_timeout_solo_con_interruptor(tmp_path, monkeypatch):
    veces = []

    def lectura(c, a):
        veces.append(1)
        if len(veces) == 1:
            time.sleep(0.4)
        return "dato"
    reg = ToolRegistry()
    reg.register(Tool("lee", "d", OBJ, lectura, read_only=True, timeout=0.1))
    monkeypatch.delenv("ANDROMEDA_TOOL_RETRY", raising=False)
    lp = _loop(tmp_path, _script(call("lee"), ModelReply("fin")), reg)
    run(lp.run([{"role": "user", "content": "x"}]))
    assert len(veces) == 1 and not _results(lp)[0]["ok"]                          # apagado: igual que antes
    veces.clear()
    monkeypatch.setenv("ANDROMEDA_TOOL_RETRY", "1")
    lp = _loop(tmp_path, _script(call("lee", x="b"), ModelReply("fin")), reg)
    run(lp.run([{"role": "user", "content": "x"}]))
    assert len(veces) == 2 and _results(lp)[0]["ok"]
