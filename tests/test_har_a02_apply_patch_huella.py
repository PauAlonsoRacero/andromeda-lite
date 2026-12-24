"""HAR-A02: apply_patch (diff unificado, un archivo, todo o nada) y huella {sha, bytes, líneas} tras escribir."""
from __future__ import annotations

import hashlib

import pytest

from app.agent.patch_apply import PatchError, apply_patch, parse_hunks
from app.agent.tools import ToolContext, ToolError
from app.core.workspace import Workspace

BASE = "def f():\n    return 1\n\n\ndef g():\n    return 2\n"


# ── aplicador ────────────────────────────────────────────────────────────────────────────────────
def test_parche_con_cabeceras_y_dos_bloques():
    patch = ("--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n def f():\n-    return 1\n+    return 10\n"
             "@@ -5,2 +5,2 @@\n def g():\n-    return 2\n+    return 20\n")
    r = apply_patch(BASE, patch, "app.py")
    assert r.text == BASE.replace("return 1\n", "return 10\n").replace("return 2\n", "return 20\n")
    assert r.hunks == 2 and not r.tolerant


def test_numeros_de_linea_erroneos_no_importan_manda_el_contexto():
    patch = "@@ -99,2 +99,2 @@\n def g():\n-    return 2\n+    return 3\n"
    assert apply_patch(BASE, patch, "app.py").text.endswith("return 3\n")


def test_bloque_sin_cabecera_arroba():
    patch = " def f():\n-    return 1\n+    return 5\n"
    assert "return 5" in apply_patch(BASE, patch, "app.py").text


def test_todo_o_nada_si_un_bloque_no_encaja():
    patch = ("@@ -1,2 +1,2 @@\n def f():\n-    return 1\n+    return 10\n"
             "@@ -5,2 +5,2 @@\n def no_existe():\n-    return 2\n+    return 20\n")
    with pytest.raises(PatchError, match="bloque 2 de 2"):
        apply_patch(BASE, patch, "app.py")


def test_ambiguo_no_adivina():
    texto = "x = 1\ny = 2\nx = 1\ny = 2\n"
    with pytest.raises(PatchError):
        apply_patch(texto, "@@\n x = 1\n-y = 2\n+y = 3\n", "a.py")


def test_insercion_sin_contexto_se_rechaza():
    with pytest.raises(PatchError, match="contexto"):
        apply_patch(BASE, "@@ -0,0 +1 @@\n+import os\n", "app.py")


@pytest.mark.parametrize("patch,motivo", [
    ("", "vacío"),
    ("--- /dev/null\n+++ b/nuevo.py\n@@ -0,0 +1 @@\n+x\n", "write_file"),
    ("--- a/app.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n", "delete"),
    ("--- a/otro.py\n+++ b/otro.py\n@@\n def f():\n-    return 1\n+    return 2\n", "no para"),
    ("--- a/app.py\n+++ b/app.py\n@@\n def f():\n-    return 1\n+    return 2\n--- a/b.py\n+++ b/b.py\n@@\n x\n-y\n+z\n",
     "varios archivos"),
    ("@@\n def f():\n     return 1\n", "nada que cambiar"),
    ("esto no es un diff\n", "no reconocida"),
])
def test_parches_invalidos_dicen_que_corregir(patch, motivo):
    with pytest.raises(PatchError, match=motivo):
        parse_hunks(patch, "app.py")


def test_linea_quitada_que_empieza_por_dos_guiones_no_es_cabecera():
    texto = "a\n-- comentario sql\nb\n"
    r = apply_patch(texto, "@@\n a\n--- comentario sql\n b\n", "q.sql")
    assert r.text == "a\nb\n"


def test_tolerante_con_sangria_y_crlf():
    texto = "def f():\r\n\treturn 1\r\n"
    r = apply_patch(texto, "@@\n def f():\n-    return 1\n+    return 2\n", "f.py")
    assert "return 2" in r.text and "\r\n" in r.text and r.tolerant


def test_tope_de_tamano():
    with pytest.raises(PatchError, match="demasiado grande"):
        parse_hunks("@@\n x\n-y\n+" + "z" * 200_001 + "\n", "a")


# ── herramienta ──────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def ctx(tmp_path):
    ws = Workspace(tmp_path)
    ws.write("app.py", BASE)
    return ToolContext(workspace=ws)


def _reg(**kw):
    from app.agent.registry import build_registry
    return build_registry(web=False, memory=False, cli=False, **kw)


def test_solo_se_anuncia_en_code():
    assert "apply_patch" not in _reg()._tools
    assert "apply_patch" in _reg(patch=True)._tools


def test_herramienta_aplica_y_devuelve_huella_sin_releer(ctx):
    reg = _reg(patch=True)
    out = reg.call("apply_patch", {"path": "app.py", "patch": "@@\n def f():\n-    return 1\n+    return 7\n"}, ctx)
    nuevo = ctx.workspace.read("app.py")
    assert "return 7" in nuevo
    sha = hashlib.sha256(nuevo.encode()).hexdigest()[:12]
    assert f"sha256 {sha}" in out and f"{len(nuevo.encode())} bytes" in out and "6 líneas" in out


def test_herramienta_fallida_no_toca_el_archivo(ctx):
    reg = _reg(patch=True)
    with pytest.raises(ToolError):
        reg.call("apply_patch", {"path": "app.py", "patch": "@@\n def zzz():\n-    return 1\n+    return 7\n"}, ctx)
    assert ctx.workspace.read("app.py") == BASE


def test_write_y_edit_devuelven_huella(ctx):
    reg = _reg()
    out = reg.call("write_file", {"path": "n.txt", "content": "hola\nadiós"}, ctx)
    sha = hashlib.sha256("hola\nadiós".encode()).hexdigest()[:12]
    assert f"sha256 {sha}" in out and "2 líneas" in out
    out = reg.call("edit_file", {"path": "n.txt", "find": "hola", "replace": "buenas"}, ctx)
    assert out.startswith("Editado n.txt (1 reemplazo(s))")           # el prefijo de antes se conserva
    assert hashlib.sha256("buenas\nadiós".encode()).hexdigest()[:12] in out


# ── permisos: igual que edit_file, y lo mostrado es el parche literal ────────────────────────────
def test_permisos_igual_que_edit_file(tmp_path):
    from app.agent.permissions import PermissionEngine
    ws = Workspace(tmp_path)
    ws.write("app.py", BASE)
    reg = _reg(patch=True)
    patch = "@@\n def f():\n-    return 1\n+    return 2\n"
    for modo, esperado in (("ask", "ask"), ("accept_edits", "allow"), ("plan", "deny")):
        eng = PermissionEngine(reg, ws, mode=modo)
        d_patch = eng.decide("apply_patch", {"path": "app.py", "patch": patch})
        d_edit = eng.decide("edit_file", {"path": "app.py", "find": "a", "replace": "b"})
        assert d_patch.action == d_edit.action == esperado, modo
    assert PermissionEngine(reg, ws, mode="ask").preview("apply_patch", {"path": "app.py", "patch": patch}).endswith(patch)


def test_matriz_y_clasificaciones_la_tratan_como_escritura():
    from app.agent.policy import GROUPS
    from app.core.policy_decl import _WRITE
    from app.eventlog.types import FILE_WRITE, TOOL_KIND
    assert "apply_patch" in _WRITE and TOOL_KIND["apply_patch"] == FILE_WRITE
    assert "apply_patch" in GROUPS["@escritura"]
