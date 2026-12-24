"""CODE-03: los modos de permisos que ve la UI salen del motor real (matriz SEC-07); un modo desconocido no existe (falla cerrado)."""
from fastapi.testclient import TestClient

from app.agent.permission_matrix import MODOS, calcular
from app import create_app


def _get():
    with TestClient(create_app(), base_url="http://127.0.0.1:8771") as c:
        return c.get("/api/agent/permission-modes").json()


def test_modos_son_los_del_motor():
    d = _get()
    assert [m["id"] for m in d["modes"]] == list(MODOS)
    assert d["default"] == "ask"


def test_resumen_coincide_con_la_matriz():
    d = _get()
    filas = calcular()
    for m in d["modes"]:
        for accion in ("allow", "ask", "deny"):
            esperado = sum(1 for f in filas if f[m["id"]] == accion)
            assert m["counts"][accion] == esperado, (m["id"], accion)


def test_plan_no_permite_nada_que_modifique():
    d = _get()
    plan = next(m for m in d["modes"] if m["id"] == "plan")
    assert plan["writes"] is False
    assert all(f["plan"] != "allow" for f in calcular() if not f["read_only"])


def test_sin_permisos_implicitos():
    """Ejecutar comandos nunca es automático; en «pedir» tampoco lo destructivo; con «aceptar ediciones» solo editar archivos."""
    for f in calcular():
        if f["risk"] == "execute":
            assert f["ask"] != "allow" and f["accept_edits"] != "allow", f["tool"]
        if f["risk"] == "destructive":
            assert f["ask"] != "allow", f["tool"]
            assert f["accept_edits"] != "allow" or f["category"] == "files", f["tool"]


def test_modo_desconocido_se_rechaza(tmp_path):
    import pytest

    from app.agent.permissions import PermissionEngine
    from app.agent.registry import build_registry
    from app.core.workspace import Workspace
    for raro in ("bypass", "dontAsk", "yolo", ""):
        with pytest.raises(ValueError):
            PermissionEngine(build_registry(), Workspace(root=tmp_path), mode=raro)

