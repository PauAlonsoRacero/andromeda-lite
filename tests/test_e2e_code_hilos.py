"""Hilos de Andromeda Code (23-dic) en Chromium real: cada hilo con lo suyo, su «Revisión», su carpeta aislada y el tablero."""
import json
import subprocess

import pytest
from test_e2e_code_funciona import code
from test_e2e_code_orquestador import foto, guion


def commit(root):
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "base"], check=True)


def escribe(rel, texto):
    return guion({"name": "write_file", "args": {"path": rel, "content": texto}}, {"dice": f"Escrito {rel}"})


def abre_hilos(p):
    p.get_by_test_id("code-dock-toggle").click()
    p.get_by_test_id("code-launch-threads").click()
    p.get_by_test_id("threads-pane").wait_for()


def nuevo(p, tarea, aislado=False):
    p.get_by_test_id("thr-new").click()
    p.get_by_test_id("thr-task").fill(tarea)
    if aislado:
        p.get_by_test_id("thr-apart").check()
    p.get_by_test_id("thr-create").click()
    p.get_by_test_id("thread-view").wait_for()


@pytest.mark.e2e
def test_dos_hilos_cada_uno_con_su_revision_y_su_carpeta(tmp_path):
    from playwright.sync_api import expect
    with code(tmp_path) as (p, root):
        commit(root)
        abre_hilos(p)
        nuevo(p, "Escribe la nota uno " + escribe("uno.md", "# Uno\n"), aislado=True)
        vista = p.get_by_test_id("thread-view")
        flujo = p.get_by_test_id("thr-flow")
        expect(flujo).to_have_attribute("data-flow", "in_review", timeout=30000)
        assert not (root / "uno.md").exists()                                      # su carpeta no se toca hasta decidirlo
        p.get_by_test_id("thread-pin-add").click()                                 # un archivo fijado es solo de este hilo
        p.get_by_test_id("thread-pin-input").fill("calc")
        p.get_by_test_id("thread-files").get_by_role("button", name="calc.py", exact=True).click()
        expect(p.get_by_test_id("thread-files").locator("span.thr-pin")).to_have_count(1)
        rev = p.get_by_test_id("thread-review")
        expect(rev).to_contain_text("1 archivo")
        p.get_by_test_id("thread-review-toggle").click()
        expect(rev.get_by_test_id("review-file")).to_have_count(1)
        expect(rev).to_contain_text("uno.md")
        p.wait_for_timeout(400)
        foto(p, "hilo-revision")
        vista.locator(".thr-head .ui-icon-btn").first.click()

        nuevo(p, "Escribe la nota dos " + escribe("dos.md", "# Dos\n"), aislado=True)
        expect(flujo).to_have_attribute("data-flow", "in_review", timeout=30000)
        expect(vista).not_to_contain_text("uno.md")                                # nada del otro hilo
        expect(p.get_by_test_id("thread-files").locator("span.thr-pin")).to_have_count(0)
        p.get_by_test_id("thread-review-toggle").click()
        expect(rev).to_contain_text("dos.md")
        expect(rev).not_to_contain_text("uno.md")
        p.get_by_test_id("tree-apply").click()
        expect(p.get_by_test_id("tree-apply")).to_have_count(0)
        assert (root / "dos.md").read_text(encoding="utf-8") == "# Dos\n" and not (root / "uno.md").exists()
        vista.locator(".thr-head .ui-icon-btn").first.click()

        p.get_by_test_id("thr-board").click()                                      # tablero: los dos están por revisar
        col = p.get_by_test_id("board-in_review")
        expect(col.locator(".thr-bcard")).to_have_count(2)
        p.get_by_test_id("thr-parallel-2").click()
        expect(p.get_by_test_id("thr-parallel-2")).to_have_attribute("aria-checked", "true")
        p.wait_for_timeout(500)
        foto(p, "tablero")
        col.locator(".thr-bcard", has_text="uno").get_by_role("button", name="Revisión").click()
        expect(p.get_by_test_id("thread-review-toggle")).to_have_attribute("aria-expanded", "true")
        expect(rev).to_contain_text("uno.md")
        p.get_by_test_id("thr-menu").click()                                       # borrarlo avisa de que tiene cambios sin llevar
        p.get_by_test_id("thr-delete").click()
        p.get_by_test_id("thr-delete-go").click()
        expect(p.get_by_test_id("thr-delete-confirm")).to_contain_text("se pierden")
        p.get_by_test_id("thr-delete-go").click()
        expect(vista).to_have_count(0)
        assert not (root / "uno.md").exists()
        hilos = p.evaluate("async()=>(await (await fetch('/api/code/threads?resolved=1')).json()).threads.length")
        assert hilos == 1, json.dumps(hilos)


@pytest.mark.e2e
def test_un_clic_deja_la_carpeta_como_antes_del_turno(tmp_path):
    from playwright.sync_api import expect
    with code(tmp_path) as (p, root):
        antes = (root / "calc.py").read_text(encoding="utf-8")
        abre_hilos(p)
        nuevo(p, "Arregla la suma " + guion({"name": "edit_file", "args": {"path": "calc.py", "find": "a - b", "replace": "a + b"}}, {"dice": "Arreglado"}))
        permiso = p.get_by_test_id("thread-view").get_by_test_id("approval-card")      # el permiso se pide dentro del hilo y dice qué agente lo quiere
        expect(permiso.get_by_test_id("approval-agent")).to_be_visible(timeout=20000)
        permiso.get_by_test_id("approval-once").click()
        expect(p.get_by_test_id("thr-flow")).to_have_attribute("data-flow", "in_review", timeout=30000)
        assert "a + b" in (root / "calc.py").read_text(encoding="utf-8")
        p.get_by_test_id("thread-review-toggle").click()
        p.get_by_test_id("thread-review").get_by_test_id("rewind-open").click()
        expect(p.get_by_text("Todo está como antes de ese turno.").first).to_be_visible()      # aviso y anuncio para lectores de pantalla
        assert (root / "calc.py").read_text(encoding="utf-8") == antes
