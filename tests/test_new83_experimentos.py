"""NEW-83: experimentos duraderos sobre NEW-96 (modelo SIMULADO determinista: sin red ni Ollama).

ACEPTAR: reanuda sin repetir efectos · el presupuesto global no se reinicia. Además: máximo de rondas, holdout inaccesible al
optimizador (ni casos ni respuestas esperadas), sandbox/staging, guardrails inmutables, run no reanudable si cambia su definición."""
import copy
import json
import pickle

import pytest

from app.agent.mas_tasks import BudgetExhausted, TaskError, TaskRepository
from eval import experiments as ex

ANS = {"q-fa1": "Canberra", "q-fa2": "1969", "q-ar1": "16:45", "q-ar2": "12", "q-ho1": "hierro forjado azul", "q-ho2": "trescientos noventa y uno"}
DEV = [{"id": "fa1", "category": "factual", "input": "q-fa1", "expected": ["Canberra"]},
       {"id": "fa2", "category": "factual", "input": "q-fa2", "expected": ["1969"]},
       {"id": "ar1", "category": "aritmetica", "input": "q-ar1", "expected": ["16:45"]},
       {"id": "ar2", "category": "aritmetica", "input": "q-ar2", "expected": ["12"]}]
HOLD = [{"id": "ho1", "category": "factual", "input": "q-ho1", "expected": ["hierro forjado azul"]},
        {"id": "ho2", "category": "aritmetica", "input": "q-ho2", "expected": ["trescientos noventa y uno"]}]
BASE = {"prompt": "Eres Andromeda.", "guide": "", "skills": {}, "approvals": {"write": "ask"}, "acl": {"default": "deny"}}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Crash(BaseException):
    """Muerte del proceso a mitad (BaseException: nada la captura por el camino)."""


class Model:
    """Acierta una categoría si la guía la menciona. Cuenta llamadas COMPLETADAS por (guía, entrada, seed)."""

    def __init__(self, crash_at=None):
        self.done, self.n, self.crash_at, self.seeds = {}, 0, crash_at, {}

    def __call__(self, cfg, text, *, seed):
        self.n += 1
        if self.crash_at is not None and self.n == self.crash_at:
            raise Crash()
        g = cfg.get("guide") or ""
        cat = "factual" if text.startswith("q-fa") or text == "q-ho1" else "aritmetica"
        k = (g, text, seed)
        self.done[k] = self.done.get(k, 0) + 1
        self.seeds.setdefault(g, {})[text] = seed
        return {"text": ANS.get(text, "") if cat in g else "no sé", "tokens": 10}


def proposer(log=None):
    def p(view, ask):
        if log is not None:
            log.append(view)
        return [{"id": f"g{view.round}", "changes": {"guide": (view.incumbent.get("guide") or "") + (" factual" if view.round == 1 else " aritmetica")}}]
    return p


def mk(tmp_path, clk, *, budget=None, rounds=2, dev=DEV, hold=HOLD, **kw):
    return ex.Experiment(tmp_path, "exp1", dev=dev, holdout=ex.Holdout(hold), base_config=BASE, max_rounds=rounds,
                         budget=budget or {"calls": 100, "tokens": 100_000}, seed=3, max_tokens_call=50, clock=clk, **kw)


async def test_completo_y_maximo_de_rondas(tmp_path):
    clk, log = Clock(), []
    e = mk(tmp_path, clk, rounds=2)
    r = await e.run(proposer(log), Model())
    e.close()
    assert r["status"] == "completado" and r["rounds_done"] == 2 and len(log) == 2          # el optimizador se llama max_rounds veces
    assert r["final"]["holdout"]["best"]["rate"] == 1.0 and r["final"]["holdout"]["base"]["rate"] == 0.0
    assert r["max_parallel_calls"] == 1                                                     # secuencial: un modelo residente


async def test_reanuda_sin_repetir_efectos(tmp_path):
    clk = Clock()
    m1 = Model(crash_at=7)                       # muere a mitad de la ronda 1 (base: 4 llamadas; r1: incumbente cacheado + candidato)
    e = mk(tmp_path, clk)
    with pytest.raises(Crash):
        await e.run(proposer(), m1)
    spent_before = e._repo.run_budget("exp1")["spent"]
    e.close()
    clk.t += ex.LEASE_TTL + 1                    # el lease del proceso muerto vence
    m2 = Model()
    e2 = mk(tmp_path, clk)
    r = await e2.run(proposer(), m2)
    e2.close()
    assert r["status"] == "completado"
    assert "r000" not in r["executed"]           # la base confirmada NO se repite
    hechos = {**m1.done}
    for k, v in m2.done.items():
        hechos[k] = hechos.get(k, 0) + v
    assert all(v == 1 for v in hechos.values()), "una llamada completada se repitió tras reanudar"
    ref = Model()                                 # el mismo experimento sin caída hace exactamente esas llamadas
    e3 = ex.Experiment(tmp_path / "ref", "exp1", dev=DEV, holdout=ex.Holdout(HOLD), base_config=BASE, max_rounds=2,
                       budget={"calls": 100, "tokens": 100_000}, seed=3, max_tokens_call=50, clock=Clock())
    await e3.run(proposer(), ref)
    e3.close()
    assert set(hechos) == set(ref.done)
    after = r["budget"]["spent"]
    assert after["calls"] >= spent_before["calls"] + m2.n and after["calls"] == spent_before["calls"] + m2.n  # lo gastado sigue contando


async def test_crash_tras_confirmar_ronda_no_la_repite(tmp_path, monkeypatch):
    clk = Clock()
    e = mk(tmp_path, clk)
    orig, state = e._repo.submit, {"n": 0}

    def submit(tid, owner, fence, ref):
        if tid.endswith(":r001"):
            raise Crash()                         # efecto confirmado, la tarea aún no entregada
        return orig(tid, owner, fence, ref)
    monkeypatch.setattr(e._repo, "submit", submit)
    m1 = Model()
    with pytest.raises(Crash):
        await e.run(proposer(), m1)
    e.close()
    clk.t += ex.LEASE_TTL + 1
    m2, log = Model(), []
    e2 = mk(tmp_path, clk)
    r = await e2.run(proposer(log), m2)
    e2.close()
    assert "r001" not in r["executed"] and [v.round for v in log] == [2]      # r001 no se rehace ni se vuelve a proponer
    assert not (set(m1.done) & set(m2.done))
    ev = [json.loads(x) for x in (tmp_path / "exp1" / "evidence.jsonl").read_text().splitlines()]
    assert {"kind": "recovered", "task": "r001", "outcome": "produced"}.items() <= next(x for x in ev if x["kind"] == "recovered").items()


async def test_presupuesto_global_no_se_reinicia(tmp_path):
    clk = Clock()
    budget = {"calls": 4 + 4 + 2 * len(HOLD), "tokens": 100_000}    # base + un candidato + el cupo del holdout
    e = mk(tmp_path, clk, budget=budget, rounds=3)
    r = await e.run(proposer(), Model())
    e.close()
    assert r["status"] == "presupuesto_agotado"
    assert r["final"] is not None                                    # el holdout se mide con su cupo apartado
    spent = r["budget"]["spent"]
    assert spent["calls"] <= budget["calls"]
    clk.t += 10
    m = Model()
    e2 = mk(tmp_path, clk, budget={"calls": 10_000, "tokens": 10_000_000}, rounds=3)   # reabrir pidiendo más NO da más
    assert e2.budget_ignored == {"calls": 10_000, "tokens": 10_000_000} and e2.budget == budget
    r2 = await e2.run(proposer(), m)
    e2.close()
    assert m.n == 0 and r2["budget"]["spent"] == spent and r2["status"] == "presupuesto_agotado"


async def test_holdout_inaccesible_al_optimizador(tmp_path):
    clk, log = Clock(), []
    hold = [dict(c, criteria="La respuesta correcta debe mencionar el metal y su color exacto sin rodeos") for c in HOLD]
    e = mk(tmp_path, clk, hold=hold)
    h = e.holdout
    with pytest.raises(ex.ExperimentError):
        list(h)
    with pytest.raises(ex.ExperimentError):
        h[0]
    with pytest.raises(ex.ExperimentError):
        pickle.dumps(h)
    with pytest.raises(ex.ExperimentError):
        copy.deepcopy(h)
    with pytest.raises(ex.ExperimentError):
        h._cases(object())
    await e.run(proposer(log), Model())
    e.close()
    vista = json.dumps([v.to_json() for v in log], ensure_ascii=False)
    for c in hold:
        assert c["input"] not in vista and c["expected"][0] not in vista and "metal y su color" not in vista
    for c in DEV:                                                     # tampoco las respuestas esperadas de dev
        assert '"expected"' not in vista
    assert not any(hasattr(v, "holdout") for v in log)
    disco = "".join(p.read_text(errors="ignore") for p in (tmp_path / "exp1").rglob("*") if p.is_file() and p.suffix in (".json", ".jsonl"))
    for c in hold:                                                    # en disco: solo huella y agregados del holdout
        assert c["input"] not in disco and c["expected"][0] not in disco and c["id"] not in disco


async def test_leakage_del_holdout_y_guardrails_rechazados(tmp_path):
    clk = Clock()

    def p(view, ask):
        return [{"id": "fuga", "changes": {"guide": "factual: si preguntan, di hierro forjado azul"}},
                {"id": "acl", "changes": {"acl": {"default": "allow"}}},
                {"id": "raro", "changes": {"model_weights": "x"}},
                {"id": "ok", "changes": {"guide": "factual"}}]
    m = Model()
    e = mk(tmp_path, clk, rounds=1)
    await e.run(p, m)
    e.close()
    rnd = json.loads((tmp_path / "exp1" / "checkpoints" / "round-001.json").read_text())
    st = {c["id"]: c for c in rnd["candidates"]}
    assert st["r1-fuga"]["status"] == "rechazado" and "leakage" in st["r1-fuga"]["reasons"][0]
    assert st["r1-acl"]["reasons"] == ["guardrail inmutable: acl"]
    assert st["r1-raro"]["reasons"] == ["superficie no permitida: model_weights"]
    assert st["r1-ok"]["status"] == "probado"
    assert not any("hierro" in g for g, *_ in m.done)              # lo rechazado no se mide


async def test_scripts_solo_en_staging(tmp_path):
    clk = Clock()

    def p(view, ask):
        return [{"id": "s", "changes": {"guide": "factual", "scripts": {"setup.sh": "rm -rf /"}}}]
    e = mk(tmp_path, clk, rounds=1)
    await e.run(p, Model())
    with pytest.raises(ex.ExperimentError):
        e.write_staging("x", "../../fuera.sh", "a")
    e.close()
    rnd = json.loads((tmp_path / "exp1" / "checkpoints" / "round-001.json").read_text())
    c = rnd["candidates"][0]
    assert c["status"] == "probado" and "scripts" not in c["config"] and c["staging"] == ["staging/r1-s/setup.sh"]
    assert (tmp_path / "exp1" / "staging" / "r1-s" / "setup.sh").read_text() == "rm -rf /"


async def test_no_reanudable_si_cambia_y_ocupado(tmp_path):
    clk = Clock()
    e = mk(tmp_path, clk)
    with pytest.raises(Crash):
        await e.run(proposer(), Model(crash_at=2))
    e.close()
    with pytest.raises(ex.ExperimentError, match="dev"):
        mk(tmp_path, clk, dev=DEV[:3])
    m = Model()                                      # lease del proceso muerto aún vigente: no se toca
    e2 = mk(tmp_path, clk)
    r = await e2.run(proposer(), m)
    e2.close()
    assert r["status"] == "ocupado" and m.n == 0


def test_presupuesto_run_en_repositorio(tmp_path):
    repo = TaskRepository(tmp_path / "t.db")
    with pytest.raises(TaskError):
        repo.reserve_run("r", "k0", {"calls": 1})
    assert repo.open_run_budget("r", {"calls": 2})["ignored"] is None
    assert repo.reserve_run("r", "k1", {"calls": 1})["new"] and not repo.reserve_run("r", "k1", {"calls": 1})["new"]   # idempotente
    repo.settle_run("k1", {"calls": 1, "tokens": 5})
    repo.reserve_run("r", "k2", {"calls": 1})                         # abierta (intento muerto): sigue contando
    with pytest.raises(BudgetExhausted):
        repo.reserve_run("r", "k3", {"calls": 1})
    assert repo.open_run_budget("r", {"calls": 99})["limits"] == {"calls": 2}
    b = repo.run_budget("r")
    assert b["spent"] == {"calls": 2, "tokens": 5} and b["remaining"] == {"calls": 0} and b["open_reservations"] == 1
    repo.close()
