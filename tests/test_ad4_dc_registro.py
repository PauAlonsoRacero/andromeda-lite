"""DC-01: inventario de decisiones cerradas (datos + tabla + regla dura)."""
import re
from pathlib import Path

import pytest

from app.core import decision_registry as reg

RAIZ = Path(__file__).resolve().parents[1]


def test_registro_coherente():
    assert reg.validar() == []
    assert len(reg.todas()) >= 25


def test_ninguna_decision_concede_permisos_ni_las_de_permisos_usan_modelo():
    for d in reg.todas():
        assert d.concede_permisos is False, d.id
        if d.categoria == "permisos":
            assert d.tipo == "regla" and not d.usa_modelo and not d.candidata_decide, d.id
    assert reg.CONCEDE_PERMISOS_PROHIBIDO is True


def test_entrada_que_concede_permisos_se_detecta(monkeypatch):
    malo = reg.Decision(id="x.malo", tipo="modelo", categoria="permisos", opciones=("allow",), riesgo="alto", fallback="f",
                        automatiza="a", ubicacion="u", concede_permisos=True)
    monkeypatch.setattr(reg, "REGISTRO", reg.REGISTRO + (malo,))
    assert any("concede_permisos" in e for e in reg.validar())
    assert any("permisos no usan modelo" in e for e in reg.validar())


def test_tabla_markdown_incluye_todas_las_decisiones():
    doc = reg.render_markdown()
    for d in reg.todas():
        assert f"`{d.id}`" in doc


def test_ubicaciones_existen_y_simbolo_presente():
    for d in reg.todas():
        for path in re.findall(r"backend/app/[\w/]+\.py", d.ubicacion):
            assert (RAIZ / path).is_file(), f"{d.id}: {path}"
        m = re.match(r"(backend/app/[\w/]+\.py):([A-Za-z_][\w.]*)", d.ubicacion)
        if m:
            simbolo = m.group(2).split(".")[-1]
            assert simbolo in (RAIZ / m.group(1)).read_text(encoding="utf-8"), f"{d.id}: {simbolo}"


def test_guard_etapa_b_sigue_latente_nadie_cablea_set_judge():
    """Si alguien cablea `set_judge`, un `allow` del modelo relajaría un 'ask': el test obliga a revisar el registro."""
    llamadores = []
    for p in (RAIZ / "backend" / "app").rglob("*.py"):
        if p.name == "guard.py" and p.parent.name == "security":
            continue
        if re.search(r"\bset_judge\s*\(", p.read_text(encoding="utf-8", errors="ignore")):
            llamadores.append(str(p))
    d = reg.get("guard.etapa_b")
    assert d and d.estado == "latente" and d.relaja_control
    assert llamadores == [], f"set_judge cableado en {llamadores}: revisar que el modelo no pueda conceder 'allow'"


def test_toda_decision_que_relaja_control_tiene_hallazgo():
    for d in reg.todas():
        if d.relaja_control:
            assert d.hallazgo


@pytest.mark.parametrize("did", ["permisos.agente", "seguridad.guardian_reglas", "voz.intenciones"])
def test_decisiones_deterministas_no_son_candidatas(did):
    assert reg.get(did).candidata_decide is False and reg.get(did).tipo == "regla"


def test_rutas_de_solo_lectura(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routes import ad4_decisions
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    app = FastAPI()
    app.include_router(ad4_decisions.router)
    c = TestClient(app)
    j = c.get("/api/decisions").json()
    assert j["enabled"] is False and j["problemas"] == [] and len(j["decisiones"]) == len(reg.todas())
    assert c.get("/api/decisions/calibracion").json()["registros"] == []
    assert c.get("/api/decisions/sensibilidad").json()["informes"] == []
    assert c.get("/api/decisions/goal.evaluador").json()["opciones"] == ["met", "impossible", "continue"]
    assert c.get("/api/decisions/nope").status_code == 404
    assert c.post("/api/decisions").status_code == 405 and c.delete("/api/decisions/goal.evaluador").status_code == 405
