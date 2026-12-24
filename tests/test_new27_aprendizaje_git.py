"""NEW-27 — Aprendizaje versionado en git con curación (local, sin push).

Aceptación: dos ejecuciones simultáneas no se pisan; una rama rechazada no afecta a la principal; revertir un commit restaura el
comportamiento anterior. Además: cada ejecución arranca desde la rama aprobada; no se ejecutan hooks del repositorio importado; no
hay remoto ni push; exportación de skills y workflows a la rama de la ejecución.
"""
import shutil
import subprocess
import threading

import pytest

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="sin git")


@pytest.fixture
def datos(tmp_path, monkeypatch):
    d = tmp_path / "datos"
    d.mkdir()
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(d))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_GUARD", "0")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    return d


def _repo(datos):
    from app.skills.learning_git import LearningRepo
    r = LearningRepo(datos, "user")
    r.init()
    return r


SK = "skills/resumir/SKILL.md"


def test_cada_ejecucion_en_su_rama_desde_main_y_concurrencia(datos):
    repo = _repo(datos)
    errores, shas = [], {}

    def ejecucion(i):
        try:
            repo.start_run(f"e{i}")
            for j in range(3):
                shas[i] = repo.propose(f"e{i}", {f"notas/e{i}.md": f"aprendido {i}.{j}\n", "comun.md": f"version de e{i}\n"}, f"e{i} paso {j}")
        except Exception as exc:                                              # noqa: BLE001
            errores.append(exc)
    hs = [threading.Thread(target=ejecucion, args=(i,)) for i in range(2)]
    for h in hs:
        h.start()
    for h in hs:
        h.join()
    assert errores == []
    # Cada rama tiene SOLO lo suyo; main sigue intacta
    assert repo.read("notas/e0.md", "run/e0") == "aprendido 0.2\n" and repo.read("notas/e1.md", "run/e0") is None
    assert repo.read("comun.md", "run/e1") == "version de e1\n" and repo.read("comun.md") is None
    ps = {p["run_id"]: p for p in repo.proposals()}
    assert ps["e0"]["status"] == ps["e1"]["status"] == "open" and ps["e0"]["commits"] == 3
    # Curación: la primera entra; la segunda choca en comun.md → se aborta y main queda como estaba
    head0 = repo.approve("e0")
    assert repo.read("comun.md") == "version de e0\n"
    from app.skills.learning_git import LearningError
    with pytest.raises(LearningError) as exc:
        repo.approve("e1")
    assert exc.value.code == "learn_conflict"
    assert repo.status()["head"] == head0 and repo.read("comun.md") == "version de e0\n"
    # Una ejecución nueva arranca desde lo APROBADO
    wt = repo.start_run("e2")
    assert (wt / "comun.md").read_text() == "version de e0\n" and (wt / "notas" / "e0.md").exists()


def test_rama_rechazada_no_afecta_a_main(datos):
    repo = _repo(datos)
    repo.start_run("buena")
    repo.propose("buena", {SK: "v1\n"}, "v1")
    repo.approve("buena")
    head = repo.status()["head"]
    repo.start_run("mala")
    repo.propose("mala", {SK: "instrucción dañina\n", "extra.md": "x"}, "mala")
    assert "instrucción dañina" in repo.diff("mala")
    repo.reject("mala")
    assert repo.status()["head"] == head and repo.read(SK) == "v1\n" and repo.read("extra.md") is None
    p = {x["run_id"]: x for x in repo.proposals()}["mala"]
    assert p["status"] == "rejected" and p["branch"] == "rejected/mala"          # no se borra: queda para auditar
    assert repo.read(SK, "rejected/mala") == "instrucción dañina\n"
    from app.skills.learning_git import LearningError
    with pytest.raises(LearningError):
        repo.start_run("mala")                                                  # un id rechazado no se reutiliza


def test_revertir_restaura_el_comportamiento_anterior(datos):
    repo = _repo(datos)
    repo.start_run("a")
    repo.propose("a", {SK: "procedimiento v1\n"}, "v1")
    repo.approve("a")
    repo.start_run("b")
    repo.propose("b", {SK: "procedimiento v2\n"}, "v2")
    fusion_b = repo.approve("b")
    assert repo.read(SK) == "procedimiento v2\n"
    repo.revert(fusion_b)
    assert repo.read(SK) == "procedimiento v1\n"
    wt = repo.start_run("c")                                                    # lo siguiente parte del estado anterior
    assert (wt / SK).read_text() == "procedimiento v1\n"
    assert [c["subject"] for c in repo.log(3)][0].startswith("Revert")           # historia conservada, no reescrita
    from app.skills.learning_git import LearningError
    with pytest.raises(LearningError):
        repo.revert("zzz")


def test_importar_sin_hooks_sin_remoto_y_solo_local(datos, tmp_path):
    src = tmp_path / "ajeno"
    src.mkdir()
    marca = tmp_path / "HOOK_EJECUTADO"
    env = {"GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}

    def g(*a):
        subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@x", *a], cwd=src, check=True, capture_output=True, env=env)
    g("init", "-q", "-b", "main")
    (src / SK.rsplit("/", 1)[0]).mkdir(parents=True)
    (src / SK).write_text("compartida\n")
    g("add", "-A")
    g("commit", "-q", "-m", "inicio")
    for h in ("post-checkout", "post-merge", "pre-commit", "post-commit", "reference-transaction"):
        hp = src / ".git" / "hooks" / h
        hp.write_text(f"#!/bin/sh\ntouch {marca}\n")
        hp.chmod(0o755)
    (src / ".githooks").mkdir()
    (src / ".githooks" / "post-checkout").write_text(f"#!/bin/sh\ntouch {marca}\n")
    (src / ".githooks" / "post-checkout").chmod(0o755)
    g("config", "core.hooksPath", ".githooks")
    from app.skills.learning_git import LearningError, LearningRepo
    repo = LearningRepo(datos, "project-demo")
    for mala in ("https://example.com/x.git", "git@github.com:a/b.git", "ssh://h/x", "host:repo"):
        with pytest.raises(LearningError) as exc:
            repo.import_from(mala)
        assert exc.value.code == "learn_local_only"
    st = repo.import_from(src)
    assert st["remotes"] == [] and repo.read(SK) == "compartida\n"
    repo.start_run("r1")
    repo.propose("r1", {SK: "mejorada\n"}, "mejora")
    repo.approve("r1")
    assert not marca.exists()                                                   # ningún hook del repositorio importado se ejecutó
    assert not list((repo.repo / ".git" / "hooks").glob("*"))


def test_rutas_http_y_exportacion(datos, monkeypatch):
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as cl:
        _http(cl, datos)


def _http(cl, datos):
    assert cl.get("/api/learning/user").json()["exists"] is False
    assert cl.get("/api/learning/../etc").status_code in (404, 400)
    assert cl.get("/api/learning/otro").json()["error"] == "learn_bad_scope"
    assert cl.post("/api/learning/user/runs", json={}).json()["error"] == "learn_no_repo"
    assert cl.post("/api/learning/user/init").json()["exists"] is True
    rid = cl.post("/api/learning/user/runs", json={"run_id": "h1"}).json()["run_id"]
    assert cl.put(f"/api/learning/user/runs/{rid}/files", json={"files": {"../fuera": "x"}}).json()["error"] == "learn_bad_path"
    assert cl.put(f"/api/learning/user/runs/{rid}/files", json={"files": {".git/config": "x"}}).status_code == 400
    r = cl.put(f"/api/learning/user/runs/{rid}/files", json={"files": {"notas/a.md": "hola\n"}, "message": "nota"})
    assert r.status_code == 200 and len(r.json()["commit"]) == 40
    # Exportar un workflow (NEW-25) a la rama de la ejecución
    from app.skills import workflows as wf
    from app.skills.workflow_store import WorkflowStore
    WorkflowStore(datos).save({"format": wf.FORMAT, "id": "wf-a", "name": "a", "steps": [{"id": "x", "type": "agent", "prompt": "p"}]},
                              origin="text")
    r = cl.post(f"/api/learning/user/runs/{rid}/snapshot", json={"workflow": "wf-a"})
    assert r.status_code == 200 and r.json()["files"] == ["workflows/wf-a.json"]
    # Exportar una skill del registro (la misma exportación portable de NEW-40)
    reg = cl.app.state.skill_registry
    sid = reg.list_skills()[0]["id"]
    r = cl.post(f"/api/learning/user/runs/{rid}/snapshot", json={"skill": sid})
    assert r.status_code == 200 and f"skills/{sid}/SKILL.md" in r.json()["files"]
    assert cl.post(f"/api/learning/user/runs/{rid}/snapshot", json={"skill": "no-existe"}).status_code == 404
    assert "notas/a.md" in cl.get(f"/api/learning/user/runs/{rid}/diff").json()["diff"]
    head = cl.post(f"/api/learning/user/runs/{rid}/approve").json()["head"]
    assert cl.get("/api/learning/user/file", params={"path": "notas/a.md"}).json()["content"] == "hola\n"
    assert cl.get("/api/learning/user/file", params={"path": "nada.md"}).status_code == 404
    assert cl.post("/api/learning/user/runs", json={"run_id": "h2"}).status_code == 200
    cl.put("/api/learning/user/runs/h2/files", json={"files": {"notas/b.md": "b\n"}})
    assert cl.post("/api/learning/user/runs/h2/reject").json() == {"rejected": True}
    assert cl.post("/api/learning/user/revert", json={"commit": head}).status_code == 200
    assert cl.get("/api/learning/user/file", params={"path": "notas/a.md"}).status_code == 404
    st = cl.get("/api/learning/user").json()
    assert {p["run_id"]: p["status"] for p in st["proposals"]} == {"h1": "merged", "h2": "rejected"} and st["remotes"] == []
    assert cl.post("/api/learning/user/import", json={"path": "https://x/y.git"}).json()["error_key"] == "err.learn_local_only"
