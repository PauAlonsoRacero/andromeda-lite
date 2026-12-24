"""PMN-014 — leases por recursos, diffs stale y aprobación humana antes de integrar (sin git, sin ejecutar nada)."""
import subprocess

import pytest

from app.agent.mas_claims import ClaimConflict, ClaimRegistry
from app.agent.mas_tasks import TaskRepository
from app.core.coordinator import board as bd
from app.core.coordinator import integration as it
from app.core.coordinator.coordinator import Coordinator, NotHuman
from app.core.coordinator.store import CoordinatorStore

PID = "proj-0001-abcdef"


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "ws"; root.mkdir()
    repo, store = TaskRepository(tmp_path / "t.db", max_active=2), CoordinatorStore(tmp_path / "c.db")
    c = Coordinator(store, repo, None, snapshot_fn=lambda p: {"hash": "h", "security_fingerprint": "s", "sections": []}, data_dir=tmp_path)
    c.enable(PID)
    yield c, repo, root, tmp_path
    repo.close(); store.close()


def _task(c, text, **kw):
    r = c.submit(PID, text)
    return c.accept_proposal(r["task_id"], approved_by="human", via="ui", **kw)


# ── caracterización de leases existentes ────────────────────────────────────────────────────────────
def test_caracteriza_recursos_solapados_se_serializan_aunque_haya_hueco(env):
    c, repo, root, _ = env
    a = _task(c, "Crea el informe A del trimestre", owned=["docs"])
    b = _task(c, "Redacta el anexo B de clientes", owned=["docs/anexo.md"])
    z = _task(c, "Prepara la hoja C de costes", owned=["hojas"])
    assert c.dispatch(PID).task_id == a["id"]
    assert repo.max_active == 2
    assert c.dispatch(PID).task_id == z["id"]                       # b se salta (pisa docs/), z es independiente: entra
    assert c.dispatch(PID) is None
    assert repo.get(b["id"])["status"] == "pending"
    assert it.resource_conflicts(c, PID) == [{"a": a["id"], "b": b["id"], "resources": "carpeta contenida"}]
    card = [x for x in bd.build_board(c, PID)["groups"]["queued"] if x["id"] == b["id"]][0]
    assert card["next_block"]["kind"] == "resources"


def test_caracteriza_claims_de_ruta_entre_agentes(tmp_path):
    reg = ClaimRegistry(tmp_path / "claims.db")
    reg.claim("w1", ["src/a.py"], run_id="r")
    with pytest.raises(ClaimConflict):
        reg.claim("w2", ["src/a.py"], run_id="r")
    reg.close()


# ── PMN-014 ────────────────────────────────────────────────────────────────────────────────────────
def test_proponer_no_escribe_y_aplicar_exige_persona(env):
    c, repo, root, _ = env
    t = _task(c, "Crea el informe A del trimestre", owned=["docs"])
    (root / "docs").mkdir(); (root / "docs/a.md").write_text("uno\ndos\n")
    p = it.propose_change(c, t["id"], "docs/a.md", "uno\ndos\ntres\n", root=root)
    assert (root / "docs/a.md").read_text() == "uno\ndos\n" and "+tres" in p["diff"] and p["stale"] is False and not p["outside_scope"]
    for who in (("agent", "tool"), ("human", "mensaje")):
        with pytest.raises(NotHuman):
            it.apply_proposal(c, p["id"], root=root, approved_by=who[0], via=who[1])
    assert (root / "docs/a.md").read_text() == "uno\ndos\n"
    assert it.apply_proposal(c, p["id"], root=root, approved_by="human", via="ui")["applied"]
    assert (root / "docs/a.md").read_text() == "uno\ndos\ntres\n"
    assert it.apply_proposal(c, p["id"], root=root, approved_by="human", via="ui")["applied"] is False       # una sola escritura


def test_cambio_manual_invalida_el_diff_stale(env):
    c, repo, root, _ = env
    t = _task(c, "Crea el informe A del trimestre", owned=["docs"])
    (root / "docs").mkdir(); (root / "docs/a.md").write_text("uno\ndos\n")
    p = it.propose_change(c, t["id"], "docs/a.md", "uno\ndos\ntres\n", root=root)
    (root / "docs/a.md").write_text("CAMBIO MANUAL\ndos\n")
    assert it.get_proposal(c, p["id"], root=root)["stale"] is True
    r = it.apply_proposal(c, p["id"], root=root, approved_by="human", via="ui")
    assert r["applied"] is False and "obsoleto" in r["reason"]
    assert (root / "docs/a.md").read_text() == "CAMBIO MANUAL\ndos\n"          # lo manual no se pisa


def test_rebase_fusiona_si_no_se_pisan_y_rechaza_si_se_pisan(env):
    c, repo, root, _ = env
    t = _task(c, "Crea el informe A del trimestre", owned=["docs"])
    (root / "docs").mkdir(); (root / "docs/a.md").write_text("l1\nl2\nl3\nl4\n")
    p = it.propose_change(c, t["id"], "docs/a.md", "l1\nl2\nl3\nl4\nl5\n", root=root)              # añade al final
    (root / "docs/a.md").write_text("CABECERA\nl1\nl2\nl3\nl4\n")                                    # el humano añadió arriba
    r = it.rebase(c, p["id"], root=root)
    assert r["rebased"] and not r["proposal"]["stale"]
    assert it.apply_proposal(c, p["id"], root=root, approved_by="human", via="ui")["applied"]
    assert (root / "docs/a.md").read_text() == "CABECERA\nl1\nl2\nl3\nl4\nl5\n"
    # conflicto: ambos tocan la misma línea
    (root / "docs/b.md").write_text("x\ny\nz\n")
    p2 = it.propose_change(c, t["id"], "docs/b.md", "x\nY-worker\nz\n", root=root)
    (root / "docs/b.md").write_text("x\nY-humano\nz\n")
    assert it.rebase(c, p2["id"], root=root)["conflicts"]
    assert it.get_proposal(c, p2["id"])["status"] == "conflict"
    assert it.apply_proposal(c, p2["id"], root=root, approved_by="human", via="ui")["applied"] is False
    assert (root / "docs/b.md").read_text() == "x\nY-humano\nz\n"


def test_fuera_de_alcance_y_rutas_peligrosas(env):
    c, repo, root, _ = env
    t = _task(c, "Crea el informe A del trimestre", owned=["docs"])
    p = it.propose_change(c, t["id"], "otro/x.md", "hola\n", root=root)
    assert p["outside_scope"]
    r = it.apply_proposal(c, p["id"], root=root, approved_by="human", via="ui")
    assert r["applied"] is False and "confirmación" in r["reason"] and not (root / "otro/x.md").exists()
    assert it.apply_proposal(c, p["id"], root=root, approved_by="human", via="ui", confirm_outside_scope=True)["applied"]
    for mala in ("../fuera.txt", "/etc/passwd", ".git/hooks/pre-commit", "a/.git/config"):
        with pytest.raises(it.IntegrationError):
            it.propose_change(c, t["id"], mala, "x", root=root)
    h = it.propose_change(c, t["id"], ".husky/pre-commit", "echo hola\n", root=root)               # config de hooks: sensible
    assert h["outside_scope"]


def test_integrar_no_ejecuta_nada(env, monkeypatch):
    c, repo, root, _ = env
    t = _task(c, "Crea el informe A del trimestre", owned=["."])
    (root / ".husky").mkdir(); (root / ".husky/pre-commit").write_text("echo viejo\n")
    p = it.propose_change(c, t["id"], ".husky/pre-commit", "echo nuevo\n", root=root)
    def boom(*a, **k):
        raise AssertionError("integrar no debe lanzar procesos")
    monkeypatch.setattr(subprocess, "Popen", boom); monkeypatch.setattr(subprocess, "run", boom); monkeypatch.setattr(os_system(), "system", boom)
    assert it.apply_proposal(c, p["id"], root=root, approved_by="human", via="ui", confirm_outside_scope=True)["applied"]


def os_system():
    import os
    return os


def test_deshacer_restaura_sin_git_y_no_pisa_cambios_posteriores(env):
    c, repo, root, _ = env
    assert not (root / ".git").exists()
    t = _task(c, "Crea el informe A del trimestre", owned=["docs"])
    (root / "docs").mkdir(); (root / "docs/a.md").write_text("uno\n")
    p = it.propose_change(c, t["id"], "docs/a.md", "uno\ndos\n", root=root)
    it.apply_proposal(c, p["id"], root=root, approved_by="human", via="ui")
    with pytest.raises(NotHuman):
        it.undo_proposal(c, p["id"], root=root, approved_by="agent", via="tool")
    assert it.undo_proposal(c, p["id"], root=root, approved_by="human", via="ui")["undone"]
    assert (root / "docs/a.md").read_text() == "uno\n"
    # archivo nuevo: deshacer lo borra; con edición posterior no se pisa
    p2 = it.propose_change(c, t["id"], "docs/n.md", "nuevo\n", root=root)
    it.apply_proposal(c, p2["id"], root=root, approved_by="human", via="ui")
    (root / "docs/n.md").write_text("editado después\n")
    assert it.undo_proposal(c, p2["id"], root=root, approved_by="human", via="ui")["undone"] is False
    assert (root / "docs/n.md").read_text() == "editado después\n"


def test_symlink_que_sale_del_arbol_se_rechaza(env, tmp_path):
    c, repo, root, _ = env
    t = _task(c, "Crea el informe A del trimestre", owned=["docs"])
    fuera = tmp_path / "fuera"; fuera.mkdir()
    (root / "docs").mkdir(); (root / "docs/l").symlink_to(fuera)
    with pytest.raises(it.IntegrationError):
        it.propose_change(c, t["id"], "docs/l/x.txt", "x", root=root)


def test_merge3_casos_basicos():
    assert it.merge3("a\nb\n", "a\nb\nc\n", "z\na\nb\n") == ("z\na\nb\nc\n", [])
    assert it.merge3("a\nb\n", "a\nX\n", "a\nY\n")[0] is None
    assert it.merge3("a\nb\n", "a\nX\n", "a\nX\n") == ("a\nX\n", [])
