"""N4-001..005 — integridad del ciclo de vida de paquetes (instalar / revertir / desinstalar / componentes / instantánea)."""
import json

import pytest

from app import packages as pk
from tests.test_p08_p66_paquetes import paquete


def _s(tmp_path):
    return pk.PackageStore(tmp_path / "datos")


def _activo(s, d, name="notas"):
    s.install(d)
    s.authorize(name, digest_seen=pk.digest(d))
    s.activate(name)


# N4-001 ── reinstalar la MISMA versión con otro contenido no pisa la versión en uso
def test_misma_version_con_otro_contenido_se_rechaza_y_la_activa_no_cambia(tmp_path):
    s = _s(tmp_path)
    v1 = paquete(tmp_path)
    _activo(s, v1)
    antes = pk.digest(s.root / "notas" / "1.0.0")
    otro = paquete(tmp_path, carpeta="otro")
    (otro / "skills" / "resumir" / "SKILL.md").write_text(
        "---\nname: resumir\ndescription: Cambiada. Úsala cuando pidan otra cosa.\n---\n1. Distinto.\n", encoding="utf-8")
    with pytest.raises(pk.PackageError, match="misma versión"):
        s.install(otro)
    assert pk.digest(s.root / "notas" / "1.0.0") == antes
    assert s.get("notas")["digest"] == antes and s.active_for() == ["notas"]


def test_reinstalar_exactamente_lo_mismo_es_idempotente(tmp_path):
    s = _s(tmp_path)
    v1 = paquete(tmp_path)
    _activo(s, v1)
    r = s.install(paquete(tmp_path, carpeta="copia"))
    assert r["status"] == "unchanged" and s.active_for() == ["notas"]


# N4-002 ── el rollback no fabrica una autorización que el usuario nunca dio
def test_rollback_a_version_nunca_autorizada_no_queda_autorizado_ni_activo(tmp_path):
    s = _s(tmp_path)
    s.install(paquete(tmp_path))                                   # v1 instalada, NUNCA autorizada
    s.install(paquete(tmp_path, version="1.0.1", carpeta="v101"))  # actualización sin cambio de permisos → «updated»
    assert s.get("notas")["version"] == "1.0.1"
    s.rollback("notas")
    cur = s.get("notas")
    assert cur["version"] == "1.0.0" and cur["authorized"] is None
    assert s.active_for() == []
    with pytest.raises(pk.PackageError):
        s.activate("notas")


def test_rollback_a_version_que_si_estaba_autorizada_la_conserva(tmp_path):
    s = _s(tmp_path)
    v1 = paquete(tmp_path)
    _activo(s, v1)
    s.install(paquete(tmp_path, version="1.1.0", perms={"sandbox": "workspace", "network": "allowlist", "domains": ["a.example.org"]},
                      carpeta="v11"))
    s.review("notas", accept=True)
    s.rollback("notas")
    cur = s.get("notas")
    assert cur["version"] == "1.0.0" and cur["authorized"]["digest"] == cur["digest"]


def test_rollback_detecta_version_anterior_alterada_en_disco(tmp_path):
    s = _s(tmp_path)
    _activo(s, paquete(tmp_path))
    s.install(paquete(tmp_path, version="1.0.1", carpeta="v101"))
    s.review("notas", accept=True)
    (s.root / "notas" / "1.0.0" / "skills" / "resumir" / "SKILL.md").write_text("manipulado")
    with pytest.raises(pk.PackageError, match="digest|alterad|integridad"):
        s.rollback("notas")


# N4-003 ── desinstalar no borra una versión sin lista conocida
def test_desinstalar_no_toca_versiones_desconocidas(tmp_path):
    s = _s(tmp_path)
    s.install(paquete(tmp_path))
    ajena = s.root / "notas" / "9.9.9"
    ajena.mkdir(parents=True)
    (ajena / "dato.txt").write_text("importante")
    r = s.uninstall("notas")
    assert (ajena / "dato.txt").read_text() == "importante"
    assert any("9.9.9" in k for k in r["kept"])


# N4-004 ── los componentes no leen fuera del paquete
@pytest.mark.parametrize("comp", [{"skills": ["../fuera"]}, {"skills": ["a/b"]}, {"mcp": "../../secreto.yaml"}, {"mcp": "/etc/passwd"}])
def test_componentes_fuera_del_paquete_se_rechazan(tmp_path, comp):
    d = paquete(tmp_path, skills=())
    m = json.loads((d / pk.MANIFEST).read_text())
    m["components"] = comp
    (d / pk.MANIFEST).write_text(json.dumps(m))
    (tmp_path / "fuera").mkdir(exist_ok=True)
    (tmp_path / "fuera" / "SKILL.md").write_text("---\nname: x\ndescription: x. Úsala cuando x.\n---\n1. x\n")
    (tmp_path / "secreto.yaml").write_text("servers: {}\n")
    r = pk.validate_package(d)
    assert not r["ok"] and any("fuera del paquete" in e or "no válido" in e for e in r["errors"]), r["errors"]


# N4-005 ── el digest, la validación y la copia son de la MISMA instantánea
def test_lo_instalado_coincide_con_el_digest_verificado_aunque_la_fuente_cambie_durante_la_copia(tmp_path, monkeypatch):
    s = _s(tmp_path)
    d = paquete(tmp_path)
    esperado = pk.digest(d)
    real = pk.shutil.copytree

    def muta_y_luego_copia(src, dst, *a, **k):
        (d / "skills" / "resumir" / "SKILL.md").write_text("cambiado entre el digest y la copia")   # la fuente cambia antes de copiarse
        return real(src, dst, *a, **k)

    monkeypatch.setattr(pk.shutil, "copytree", muta_y_luego_copia)
    try:
        s.install(d, expected_sha256=esperado)
    except pk.PackageError:
        return                                    # aceptable: se detecta que lo copiado no es lo verificado y no se instala nada
    assert pk.digest(s.root / "notas" / "1.0.0") == s.get("notas")["digest"]      # o bien lo instalado es coherente con su digest


def test_install_no_deja_restos_en_el_almacen_si_falla(tmp_path):
    s = _s(tmp_path)
    d = paquete(tmp_path)
    with pytest.raises(pk.PackageError):
        s.install(d, expected_sha256="0" * 64)
    assert [p.name for p in s.root.iterdir()] == ["state.json"] or list(s.root.iterdir()) == []
