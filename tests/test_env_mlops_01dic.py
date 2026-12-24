"""ENV-MLOPS (1 dic): entornos de ejecución (salida acotada, límites, venv, contenedor sin red, registro de ejecuciones, detección
paralela) y MLOps (SQLite transaccional, registro con linaje/aprobación/regresión, histórico de evaluaciones, informe, alertas)."""
import json
import multiprocessing as mp
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from app.code import environments as E
from app.code import env_provider as EP
from app.code import project_env as PE
from app.mlops.docstore import DocStore
from app.mlops.registry import ModelRegistry, RegistryError

_REAL_RUN = subprocess.run                                    # antes de que `sim` lo simule
POSIX = pytest.mark.skipif(os.name == "nt", reason="POSIX")


# ── A) entornos ───────────────────────────────────────────────────────────────

@POSIX
def test_local_provider_acota_la_salida_y_no_acumula_todo(tmp_path):
    """Antes: communicate() guardaba TODA la salida (50 MB aquí) antes de recortar."""
    prov = EP.LocalProvider()
    lease = EP.Lease(id="t", provider="local")
    prov.acquire(lease, tmp_path)
    code = "import sys\nfor _ in range(800):\n    sys.stdout.write('x'*65535+'\\n')\nsys.stdout.write('FIN')"
    r = prov.run(lease, [sys.executable, "-c", code], 30)
    assert r["exit_code"] == 0 and r["output"].endswith("FIN")
    assert len(r["output"]) <= EP.MAX_OUTPUT and r["truncated"] is True and r["bytes"] > 50_000_000


@POSIX
def test_local_provider_corta_un_productor_infinito(tmp_path, monkeypatch):
    monkeypatch.setattr(EP, "DRAIN_LIMIT", 3 * 1024 * 1024)
    prov = EP.LocalProvider()
    lease = EP.Lease(id="t", provider="local")
    prov.acquire(lease, tmp_path)
    t0 = time.time()
    r = prov.run(lease, [sys.executable, "-c", "import sys\nwhile True: sys.stdout.write('y'*1000)"], 60)
    assert time.time() - t0 < 30 and r.get("output_limit") is True and "detenido" in r["output"]


@POSIX
def test_local_provider_aplica_limites_posix_y_mata_el_arbol_al_vencer(tmp_path):
    prov = EP.LocalProvider()
    lease = EP.Lease(id="t", provider="local")
    prov.acquire(lease, tmp_path)
    r = prov.run(lease, [sys.executable, "-c", "import resource;print(resource.getrlimit(resource.RLIMIT_CPU)[0],"
                        "resource.getrlimit(resource.RLIMIT_CORE)[0],resource.getrlimit(resource.RLIMIT_FSIZE)[0])"], 10)
    cpu, core, fsize = map(int, r["output"].split())
    assert cpu == 15 and core == 0 and fsize == EP.FSIZE_LIMIT                   # plazo 10 s + 5 s de margen
    marca = f"andromeda-env-{time.time_ns()}"
    r = prov.run(lease, ["sh", "-c", f"sleep 30 # {marca} & sleep 30 # {marca}"], 1)
    assert r["timeout"] is True
    time.sleep(0.3)
    if os.path.isdir("/proc"):
        vivos = [d for d in os.listdir("/proc") if d.isdigit() and marca.encode() in _cmd(d)]
        assert vivos == []


def _cmd(d):
    try:
        return open(f"/proc/{d}/cmdline", "rb").read()
    except OSError:
        return b""


@POSIX
def test_local_usa_el_venv_del_proyecto_y_no_hereda_secretos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_FAKE_API_KEY", "sk-secreto-123456")
    venv = tmp_path / ".venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    py = venv / "bin" / "python"
    py.write_text("#!/bin/sh\nexit 0\n")
    py.chmod(0o755)
    assert PE.interpreter(tmp_path) == str(py)
    prov = EP.LocalProvider()
    lease = EP.Lease(id="t", provider="local")
    prov.acquire(lease, tmp_path)
    r = prov.run(lease, ["sh", "-c", 'echo "$VIRTUAL_ENV|${PATH%%:*}|${ANDROMEDA_FAKE_API_KEY:-vacio}"'], 10)
    assert r["output"].strip() == f"{venv}|{venv / 'bin'}|vacio"


def test_project_env_detecta_gestores_y_propone_sin_instalar(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[tool.poetry]\nname='x'\n")
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"build": "x", "test": "y"}}))
    (tmp_path / "pnpm-lock.yaml").write_text("")
    d = PE.detect(tmp_path)
    assert d["python"]["manager"] == "poetry" and d["python"]["needs_venv"] is True
    assert d["node"]["manager"] == "pnpm" and d["node"]["scripts"] == ["build", "test"]
    assert ["poetry", "install"] in d["suggested"] and ["pnpm", "install"] in d["suggested"]
    (tmp_path / "uv.lock").write_text("")
    assert PE.detect(tmp_path)["python"]["manager"] == "uv"
    assert PE.detect(tmp_path / "vacia-no-existe")["python"]["manager"] == "none"


def test_create_venv_real_y_idempotente(tmp_path):
    (tmp_path / "requirements.txt").write_text("")
    r = PE.create_venv(tmp_path)
    assert r["created"] is True and os.path.isfile(r["interpreter"])
    assert PE.create_venv(tmp_path)["created"] is False
    assert PE.detect(tmp_path)["python"]["needs_venv"] is False


def test_broker_registra_ejecuciones_sin_secretos(tmp_path):
    secreto = "sk-ant-api03-" + "A" * 40
    b = EP.EnvironmentBroker([EP.LocalProvider()])
    r = b.call(["echo", f"token={secreto}"], root=tmp_path, timeout=10)
    assert r["exit_code"] == 0
    h = b.history()
    assert len(h) == 1 and h[0]["provider"] == "local" and h[0]["exit_code"] == 0 and h[0]["duration_ms"] >= 0
    assert secreto not in json.dumps(h)
    with pytest.raises(E.EnvError):
        b.call(["no-existe-este-binario-xyz"], root=tmp_path)
    assert b.history()[0]["error"] == "exec_failed"
    assert len(b.history(limit=1)) == 1


def test_contenedor_se_crea_sin_red_ni_montajes(monkeypatch):
    llamadas = []

    def falso(argv, timeout):
        llamadas.append(argv)
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
    monkeypatch.setattr(E, "_run", falso)
    # contenedor inexistente: inspect devuelve "" → rama `run`
    env = E.Env("docker:linux", "linux", "x", backend="docker", state="stopped", extra={"exe": "docker", "image": "debian:stable-slim"})
    E.start(env)
    run = next(a for a in llamadas if "run" in a)
    assert run[run.index("--network") + 1] == "none" and "--cap-drop" in run and "no-new-privileges" in run
    assert "--memory" in run and "--pids-limit" in run and "--read-only" in run
    assert "-v" not in run and "--volume" not in run and "--mount" not in run and "--privileged" not in run


def test_contenedor_antiguo_con_red_no_se_arranca(monkeypatch):
    def falso(argv, timeout):
        if "State.Running" in " ".join(argv):
            return SimpleNamespace(returncode=0, stdout=b"false", stderr=b"")
        if "HostConfig.NetworkMode" in " ".join(argv):
            return SimpleNamespace(returncode=0, stdout=b"bridge", stderr=b"")
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
    monkeypatch.setattr(E, "_run", falso)
    env = E.Env("docker:linux", "linux", "x", backend="docker", state="stopped", extra={"exe": "docker", "image": "i"})
    with pytest.raises(E.EnvError) as ei:
        E.start(env)
    assert ei.value.code == "container_has_network"


def test_motor_docker_apagado_se_detecta_aunque_el_cliente_responda(monkeypatch):
    """`docker version --format {{.Client…}}` funciona SIN daemon: antes eso bastaba para dar el contenedor por disponible."""
    monkeypatch.setattr(E, "_which", lambda n: "/usr/bin/docker" if n == "docker" else None)

    def falso(argv, timeout):
        if "info" in argv:
            return SimpleNamespace(returncode=1, stdout=b"", stderr=b"Cannot connect to the Docker daemon")
        return SimpleNamespace(returncode=0, stdout=b"27.0.1", stderr=b"")
    monkeypatch.setattr(E, "_run", falso)
    (e,) = E.detect_container()
    assert e.available is False and e.reason == "engine_stopped"


def test_deteccion_en_paralelo_con_plazo_y_un_solo_vuelo(monkeypatch):
    def lento(nombre):
        def f():
            time.sleep(0.4)
            return [E.Env(nombre, "local", nombre, backend="local", state="booted")]
        f.__name__ = f"detect_{nombre}"
        return f
    monkeypatch.setattr(E, "_detectors", lambda: tuple(lento(n) for n in ("a", "b", "c", "d", "e")))
    monkeypatch.setattr(E, "_placeholders", lambda envs: [])
    E.clear_cache()
    t0 = time.time()
    r = E.detect_all(force=True)
    assert [e.id for e in r] == ["a", "b", "c", "d", "e"] and time.time() - t0 < 1.5      # en serie serían 2 s
    t1 = time.time()
    assert E.detect_all() is r and time.time() - t1 < 0.05                                 # caché


def test_un_detector_colgado_no_bloquea_la_lista(monkeypatch):
    def colgado():
        time.sleep(3)
        return []
    colgado.__name__ = "detect_ios"
    def ok():
        return [E.Env("local", "local", "l", backend="local", state="booted")]
    ok.__name__ = "detect_local"
    monkeypatch.setattr(E, "_detectors", lambda: (ok, colgado))
    monkeypatch.setattr(E, "_placeholders", lambda envs: [])
    monkeypatch.setattr(E, "DETECT_DEADLINE_S", 0.3)
    E.clear_cache()
    t0 = time.time()
    r = E.detect_all(force=True)
    assert time.time() - t0 < 1.5 and {e.id: e.reason for e in r}["ios"] == "detect_timeout"
    assert E._CACHE[2] == E.CACHE_FAIL_S                                                   # provisional: se reintenta pronto
    E.clear_cache()


def test_kill_tree_en_windows_usa_taskkill_del_arbol(monkeypatch):
    """Simulado (no hay Windows aquí): rama `nt` de kill_tree sin Job → `taskkill /F /T /PID`."""
    import subprocess

    from app.agent import commands as C
    vistos = []
    monkeypatch.setattr(C, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: vistos.append(argv))
    C.kill_tree(SimpleNamespace(pid=4242, kill=lambda: vistos.append("kill")))
    assert vistos[0] == ["taskkill", "/F", "/T", "/PID", "4242"] and vistos[-1] == "kill"


# ── B) MLOps ──────────────────────────────────────────────────────────────────

def _sumar(args):
    ruta, n = args
    from app.mlops.feedback import FeedbackStore
    s = FeedbackStore(ruta)
    for i in range(n):
        s.record(f"r{os.getpid()}-{i}", i % 2 == 0)


def test_feedback_no_pierde_votos_con_varios_procesos(tmp_path):
    """Antes: lock de hilo + JSON entero → dos procesos se pisaban (actualizaciones perdidas)."""
    ruta = str(tmp_path / "fb.json")
    from app.mlops.feedback import FeedbackStore
    FeedbackStore(ruta).record("seed", True)
    with mp.get_context("spawn").Pool(4) as pool:
        pool.map(_sumar, [(ruta, 25)] * 4)
    st = FeedbackStore(ruta).stats()
    assert st["total"] == 1 + 100


def test_docstore_importa_el_json_y_aparta_el_dañado(tmp_path):
    legacy = tmp_path / "x.json"
    legacy.write_text(json.dumps({"a": 1}))
    ds = DocStore(legacy, dict)
    assert ds.read() == {"a": 1} and (tmp_path / "x.json.migrated").exists() and not legacy.exists()
    roto = tmp_path / "y.json"
    roto.write_text('{"a": ')
    assert DocStore(roto, lambda: {"v": []}).read() == {"v": []}
    assert list(tmp_path.glob("y.json.corrupt-*"))


def test_docstore_base_sqlite_corrupta_se_aparta_y_sigue(tmp_path):
    legacy = tmp_path / "z.json"
    (tmp_path / "z.db").write_bytes(b"esto no es sqlite" * 50)
    ds = DocStore(legacy, lambda: {"n": 0})
    with ds.tx() as d:
        d["n"] += 1
    assert ds.read() == {"n": 1} and list(tmp_path.glob("z.db.corrupt-*"))


def test_docstore_rollback_si_el_bloque_falla(tmp_path):
    ds = DocStore(tmp_path / "r.json", lambda: {"n": 0})
    with pytest.raises(RuntimeError):
        with ds.tx() as d:
            d["n"] = 99
            raise RuntimeError("boom")
    assert ds.read() == {"n": 0}


def test_registro_linaje_historial_y_quien(tmp_path):
    reg = ModelRegistry(tmp_path / "r.json")
    a = reg.register("m:7b", digest="d1", eval_score=0.8, metrics={"tools": 0.9}, actor="pau", code_fingerprint="abc")
    b = reg.register("m:7b", digest="d2", eval_score=0.85, parent_id=a["id"], actor="pau")
    assert b["parent_id"] == a["id"] and b["created_by"] == "pau" and a["history"][0]["event"] == "registered"
    assert [x["id"] for x in reg.lineage(b["id"])] == [b["id"], a["id"]]
    with pytest.raises(RegistryError):
        reg.register("m", parent_id="inexistente")
    reg.promote(a["id"], "production", actor="pau")
    reg.promote(b["id"], "production", actor="ana")
    assert reg.get(a["id"])["stage"] == "archived" and reg.get(b["id"])["promoted_by"] == "ana"
    assert any(h["event"] == "archived" for h in reg.get(a["id"])["history"])
    # ciclo en datos dañados: no se cuelga
    with reg._doc.tx() as d:
        d["versions"][a["id"]]["parent_id"] = b["id"]
    assert len(reg.lineage(b["id"])) == 2


def test_registro_aprobacion_obligatoria_y_cuatro_ojos(tmp_path):
    reg = ModelRegistry(tmp_path / "r.json")
    v = reg.register("m", eval_score=0.9)["id"]
    reg.set_policy(require_approval=True, self_approve=False)
    with pytest.raises(RegistryError) as e:
        reg.promote(v, "production")
    assert e.value.code == "approval_required"
    reg.request_promotion(v, actor="pau", reason="listo")
    with pytest.raises(RegistryError) as e:
        reg.approve(v, "pau")
    assert e.value.code == "self_approval_forbidden"
    reg.approve(v, "ana")
    assert reg.promote(v, "production", actor="pau")["stage"] == "production"
    assert [h["event"] for h in reg.get(v)["history"]] == ["registered", "approval_requested", "approved", "stage"]
    assert reg.get(v)["approval"]["decided_by"] == "ana"


def test_registro_bloquea_regresion_y_la_alerta(tmp_path):
    reg = ModelRegistry(tmp_path / "r.json")
    bueno = reg.register("m", eval_score=0.90)["id"]
    reg.promote(bueno, "production")
    malo = reg.register("m", eval_score=0.70, metrics={"tools": 0.5})["id"]
    c = reg.regression_vs_production(malo)
    assert c["regression"] is True and c["delta"] == -0.2
    assert [r["candidate"] for r in reg.regressions()] == [malo]
    with pytest.raises(RegistryError) as e:
        reg.promote(malo, "production")
    assert e.value.code == "regression_blocked" and reg.get(bueno)["stage"] == "production"
    reg.promote(malo, "production", actor="pau", force=True, reason="riesgo aceptado")
    assert any(h["event"] == "forced" for h in reg.get(malo)["history"])
    rep = reg.audit_report()
    assert len(rep["sha256"]) == 64 and rep["production"] == malo


def test_registro_legacy_sin_campos_nuevos_sigue_funcionando(tmp_path):
    ruta = tmp_path / "old.json"
    ruta.write_text(json.dumps({"versions": {"v1": {"id": "v1", "model": "m", "version": "v1", "stage": "production",
                                                    "eval_score": 0.5, "created_at": "2026-01-01T00:00:00Z"}}}))
    reg = ModelRegistry(ruta)
    assert reg.production_model() == "m" and reg.lineage("v1")[0]["id"] == "v1"
    n = reg.register("m2", eval_score=0.9)["id"]
    reg.promote(n, "production")                               # sin política de aprobación: como siempre
    assert reg.get("v1")["stage"] == "archived"


def _resultado(tmp, nombre, plan, digest, tools, code="c1", fecha="2026-11-26 10:00"):
    bm = {"harness_tools": {"estado": "ok", "seccion": "andromeda", "puntuacion": tools, "n_items": 26, "ic95": [tools - 0.1, min(1, tools + 0.1)]},
          "ifeval": {"estado": "no_disponible", "puntuacion": None}}
    d = {"herramienta": "eval.evaluar", "plan_sha": plan, "perfil": "evaluar-rapido", "fecha": fecha, "huella_codigo": code,
         "modelos": {"gemma": {"ficha": {"digest": digest}, "benchmarks": bm}}}
    (tmp / nombre).write_text(json.dumps(d))


def test_historial_de_evaluaciones_compara_y_detecta_regresion(tmp_path):
    from app.mlops.eval_history import EvalHistory
    _resultado(tmp_path, "evaluacion-a.json", "P1", "d1", 0.92, fecha="2026-11-26 10:00")
    _resultado(tmp_path, "evaluacion-b.json", "P1", "d2", 0.60, code="c2", fecha="2026-11-30 10:00")
    _resultado(tmp_path, "evaluacion-otro-plan.json", "P2", "d9", 0.10, fecha="2026-12-01 09:00")
    (tmp_path / "evaluacion-roto.json").write_text("{no json")
    h = EvalHistory(tmp_path / "eh.json")
    assert h.scan(tmp_path) == 3 and h.scan(tmp_path) == 0                       # idempotente
    c = h.compare("gemma")
    assert c["latest"]["file"] == "evaluacion-otro-plan.json" and c["comparable"] is False   # otro plan: no se compara
    (tmp_path / "evaluacion-otro-plan.json").rename(tmp_path / "x-otro.json")
    h2 = EvalHistory(tmp_path / "eh2.json")
    h2.scan(tmp_path)
    c = h2.compare("gemma")
    assert c["comparable"] and c["digest_changed"] and c["code_changed"]
    assert [r["benchmark"] for r in c["regressions"]] == ["harness_tools"] and c["regressions"][0]["delta"] == -0.32
    assert [x["model"] for x in h2.regressions()] == ["gemma"]


def test_ruido_dentro_del_ic_no_es_regresion(tmp_path):
    from app.mlops.eval_history import EvalHistory
    _resultado(tmp_path, "evaluacion-a.json", "P1", "d1", 0.80, fecha="2026-11-26 10:00")
    _resultado(tmp_path, "evaluacion-b.json", "P1", "d1", 0.68, fecha="2026-11-30 10:00")   # -0.12 pero dentro del IC (0.70..0.90)? no: 0.68<0.70
    h = EvalHistory(tmp_path / "eh.json")
    h.scan(tmp_path)
    assert h.compare("gemma")["regressions"]
    _resultado(tmp_path, "evaluacion-b.json", "P1", "d1", 0.71, fecha="2026-11-30 10:00")
    h2 = EvalHistory(tmp_path / "eh2.json")
    h2.scan(tmp_path)
    assert h2.compare("gemma")["regressions"] == []


def test_deriva_de_calidad_genera_alertas(tmp_path):
    from app.mlops.quality_history import QualityHistory
    qh = QualityHistory(tmp_path / "q.json")
    pts = [{"t": i, "iso": "", "requests": 50, "success_rate": 99, "p50": 800, "p95": 2000, "degradation_rate": 0,
            "satisfaction": 90 if i < 3 else 50} for i in range(6)]
    qh._write({"points": pts})
    al = qh.drift_alerts()
    kinds = {(a["kind"], a["metric"]) for a in al}
    assert ("slo", "satisfaction") in kinds and ("drift", "satisfaction") in kinds


def test_informe_de_auditoria_integro_y_sin_partes_inventadas(tmp_path, monkeypatch):
    from app.mlops import report
    from app.mlops.ab_testing import ABTesting
    from app.mlops.feedback import FeedbackStore
    reg = ModelRegistry(tmp_path / "r.json")
    reg.register("m", eval_score=0.5)
    ab = ABTesting(tmp_path / "ab.json")
    ab.create("e1", ["a:1b", "b:1b"])
    fb = FeedbackStore(tmp_path / "f.json")
    fb.record("r1", True)
    st = SimpleNamespace(model_registry=reg, ab_testing=ab, feedback_store=fb)
    rep = report.build(st)
    assert rep["registry"]["versions"][0]["model"] == "m" and "e1" in rep["ab_experiments"] and rep["feedback"]["total"] == 1
    assert "quality" in rep["missing"] and "evaluations" in rep["missing"]
    md = report.to_markdown(rep)
    assert rep["sha256"] in md and "| m |" in md
    monkeypatch.setattr("app.mlops.registry._now", lambda: "2030-01-01T00:00:00Z")    # generado más tarde
    rep2 = report.build(st)
    assert rep2["sha256"] == rep["sha256"]                                           # determinista: se puede verificar


def test_rutas_registro_y_informe(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.mlops.feedback import FeedbackStore
    from app.routes import registry as rr
    app = FastAPI()
    app.include_router(rr.router, prefix="/api/registry")
    app.state.model_registry = ModelRegistry(tmp_path / "r.json")
    app.state.feedback_store = FeedbackStore(tmp_path / "f.json")
    monkeypatch.setattr(rr, "_results_dir", lambda: None)
    c = TestClient(app)
    a = c.post("/api/registry", json={"model": "m", "eval_score": 0.9, "actor": "pau", "digest": "dd"}).json()
    b = c.post("/api/registry", json={"model": "m", "eval_score": 0.5, "parent_id": a["id"]}).json()
    assert c.post(f"/api/registry/{a['id']}/promote", json={"stage": "production"}).status_code == 200
    r = c.post(f"/api/registry/{b['id']}/promote", json={"stage": "production"})
    assert r.status_code == 409 and r.json()["reason"] == "regression_blocked"
    assert c.get(f"/api/registry/{b['id']}/compare").json()["comparison"]["regression"] is True
    assert [x["id"] for x in c.get(f"/api/registry/{b['id']}/lineage").json()["lineage"]] == [b["id"], a["id"]]
    assert c.put("/api/registry/policy", json={"require_approval": True}).json()["require_approval"] is True
    assert c.get("/api/registry/regressions").json()["regressions"][0]["candidate"] == b["id"]
    rep = c.get("/api/registry/audit").json()
    assert len(rep["sha256"]) == 64 and rep["registry"]["production"] == a["id"]
    assert "attachment" in c.get("/api/registry/audit?format=md").headers["content-disposition"]


# ── rutas con la app real ─────────────────────────────────────────────────────
from tests.test_uib_entornos import cli, sim  # noqa: E402,F401,F811  (fixtures)


def test_rutas_entorno_proyecto_runs_y_venv(cli, monkeypatch):  # noqa: F811
    import shutil
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: sys.executable if n.startswith("python") else None)   # `sim` lo simula ausente
    monkeypatch.setattr(subprocess, "run", _REAL_RUN)
    c, tmp = cli
    proj = tmp / "proj"
    proj.mkdir()
    (proj / "requirements.txt").write_text("")
    fid = c.post("/api/code/folders", json={"path": str(proj)}).json()["id"]
    d = c.get(f"/api/code/environments/project?folder={fid}").json()
    assert d["python"]["manager"] == "pip" and d["python"]["needs_venv"] is True
    assert c.get("/api/code/environments/project?folder=no-existe").status_code == 404
    assert c.post("/api/code/environments/project/venv", json={"folder": fid}).status_code == 428
    r = c.post("/api/code/environments/project/venv", json={"confirm": True, "folder": fid})
    assert r.status_code == 200 and r.json()["created"] is True
    assert c.get(f"/api/code/environments/project?folder={fid}").json()["python"]["needs_venv"] is False
    runs = c.get("/api/code/environments/runs?limit=5").json()
    assert isinstance(runs["runs"], list) and "active" in runs


def test_rutas_registro_aprobacion_politica_e_historial_de_evaluaciones(cli):  # noqa: F811
    c, _ = cli
    v = c.post("/api/registry", json={"model": "m", "eval_score": 0.9, "actor": "pau"}).json()["id"]
    assert c.get("/api/registry/policy").json()["require_approval"] is False
    c.put("/api/registry/policy", json={"require_approval": True, "self_approve": False})
    r = c.post(f"/api/registry/{v}/promote", json={"stage": "production"})
    assert r.status_code == 403 and r.json()["reason"] == "approval_required"
    assert c.post(f"/api/registry/{v}/request-approval", json={"actor": "pau"}).json()["approval"]["state"] == "pending"
    assert c.post(f"/api/registry/{v}/approve", json={"approver": "pau"}).status_code == 403
    assert c.post(f"/api/registry/{v}/approve", json={"approver": "ana"}).json()["approval"]["state"] == "approved"
    assert c.post(f"/api/registry/{v}/promote", json={"stage": "production", "actor": "pau"}).json()["stage"] == "production"
    rep = c.get("/api/registry/report").json()
    assert rep["production"] == v and len(rep["sha256"]) == 64
    eh = c.get("/api/registry/eval-history?refresh=1")
    assert eh.status_code == 200 and "models" in eh.json() and "regressions" in eh.json()
    assert c.get("/api/registry/eval-history?model=desconocido").json()["comparison"]["runs"] == 0
    al = c.get("/api/alerts").json()
    assert "alerts" in al
