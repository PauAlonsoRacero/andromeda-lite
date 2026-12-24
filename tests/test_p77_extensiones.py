"""P77 — conformidad y actualización de extensiones (sobre P8/P65/P66)."""
import json

import pytest

from app import packages as pk
from app.core import extensions as ex
from tests.test_p08_p66_paquetes import paquete


def _store(tmp_path):
    return pk.PackageStore(tmp_path / "datos")


def test_paquete_homonimo_de_otro_propietario_no_es_actualizacion(tmp_path):
    s = _store(tmp_path)
    a = paquete(tmp_path, author="acme")
    s.install(a)
    b = paquete(tmp_path, version="1.1.0", author="evil-corp", carpeta="b")
    with pytest.raises(pk.PackageError, match="propietario"):
        s.install(b)
    assert s.get("notas")["version"] == "1.0.0"
    c = paquete(tmp_path, version="1.1.0", carpeta="c")                       # sin autor: tampoco se acepta como el mismo
    with pytest.raises(pk.PackageError, match="propietario"):
        s.install(c)


def test_actualizacion_que_cambia_permisos_o_rompe_esquema(tmp_path):
    s = _store(tmp_path)
    s.install(paquete(tmp_path, author="acme"))
    s.authorize("notas", digest_seen=s.get("notas")["digest"])
    s.activate("notas")
    v2 = paquete(tmp_path, version="2.0.0", author="acme", perms={"sandbox": "workspace", "network": "allowlist", "domains": ["api.ejemplo.com"]}, carpeta="v2")
    r = s.install(v2)
    assert r["status"] == "pending_review" and s.get("notas")["version"] == "1.0.0"   # la anterior sigue activa
    roto = paquete(tmp_path, version="3.0.0", author="acme", carpeta="v3")
    (roto / pk.MANIFEST).write_text('{"name": "notas", "version": 3}', encoding="utf-8")
    with pytest.raises(pk.PackageError, match="inválido"):
        s.install(roto)
    assert s.get("notas")["version"] == "1.0.0" and s.active_for() == ["notas"]


def test_rollback_y_desinstalacion_no_borran_documentos_del_usuario(tmp_path):
    s = _store(tmp_path)
    s.install(paquete(tmp_path, author="acme"))
    s.authorize("notas", digest_seen=s.get("notas")["digest"])
    assert s.install(paquete(tmp_path, version="1.0.1", author="acme", carpeta="v101"))["status"] == "pending_review"
    s.review("notas", accept=True)
    doc = s.root / "notas" / "1.0.1" / "skills" / "resumir" / "mis-notas.md"
    doc.write_text("del usuario")
    s.rollback("notas")
    assert s.get("notas")["version"] == "1.0.0" and doc.exists()
    r = s.uninstall("notas")
    assert r["removed"] and not s.get("notas")
    assert doc.exists() and "mis-notas.md" in str(r["kept"])                      # lo que no venía en el paquete se queda


def test_diagnostico_unificado_por_componente(tmp_path):
    d = ex.diagnose({"format": "andromeda-plugin", "version": "1.0.0", "manifest": {"name": "x"},
                     "unsupported": ["hooks:SessionStart"], "errors": [], "requested_tools": ["run_command"]})
    assert d["compatibility"] == "adaptable" and "hooks:SessionStart" in d["affected"] and d["needs_authorization"]
    assert ex.diagnose({"errors": ["manifest roto"]})["compatibility"] == "no soportado"
    assert ex.diagnose({"blocked": ["enlace fuera de la raíz"]})["compatibility"] == "bloqueado"
    assert ex.diagnose({"format": "andromeda-plugin", "version": "1.0.0", "manifest": {}, "unsupported": [], "errors": []})["compatibility"] == "compatible"
    assert d["summary"].startswith("adaptable") and "éxito" not in d["summary"].lower()


def test_lista_de_lo_realmente_cargado(tmp_path):
    s = _store(tmp_path)
    s.install(paquete(tmp_path, author="acme"))
    assert ex.loaded(s) == []                                                     # instalado ≠ activo
    s.authorize("notas", digest_seen=s.get("notas")["digest"])
    s.activate("notas", project_id="p1")
    assert ex.loaded(s) == [] and [x["name"] for x in ex.loaded(s, "p1")] == ["notas"]
    assert ex.loaded(s, "p1")[0]["components"]["skills"] == ["resumir"]
