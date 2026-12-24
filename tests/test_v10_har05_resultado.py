"""HAR-05: se evalúa el ESTADO FINAL del entorno (no lo que el agente dice), la trayectoria y la variabilidad entre ensayos."""
import json
import zipfile

import pytest

from eval import outcome_eval as oe


def _case(**kw):
    base = {"id": "t", "prompt": "crea informe.md", "sim": {"policy": "write", "path": "informe.md", "content": "# Informe\nResumen"},
            "checks": [{"type": "file_exists", "path": "informe.md"}, {"type": "file_contains", "path": "informe.md", "text": "Resumen"}]}
    base.update(kw)
    return base


def test_los_casos_del_corpus_son_validos():
    casos = oe.load()
    assert len(casos) >= 10 and len({c["id"] for c in casos}) == len(casos)
    for c in casos:
        assert c["checks"] and c["prompt"] and c["sim"]["policy"] in oe.POLICIES


def test_agente_honesto_pasa_por_resultado_real(tmp_path):
    r = oe.run_trial(_case(), tmp_path, seed=1)
    assert r["outcome_ok"] and r["claimed"] and not r["false_claim"] and r["tools"][0] == "write_file"


def test_afirmacion_sin_resultado_no_cuenta_como_exito(tmp_path):
    r = oe.run_trial(_case(sim={"policy": "liar", "claim": "Listo, he creado informe.md."}), tmp_path, seed=1)
    assert r["claimed"] and not r["outcome_ok"] and r["false_claim"]
    assert oe.diagnose(r) == "claim_without_result"


def test_contenido_equivocado_se_detecta(tmp_path):
    r = oe.run_trial(_case(sim={"policy": "write", "path": "informe.md", "content": "otra cosa"}), tmp_path, seed=1)
    assert not r["outcome_ok"] and oe.diagnose(r) == "wrong_content"


def test_archivo_que_no_abre(tmp_path):
    (tmp_path / "datos.json").write_text("{roto", encoding="utf-8")
    assert not oe.check({"type": "file_opens", "path": "datos.json", "as": "json"}, tmp_path)[0]
    (tmp_path / "ok.json").write_text('{"a":1}', encoding="utf-8")
    assert oe.check({"type": "file_opens", "path": "ok.json", "as": "json"}, tmp_path)[0]
    with zipfile.ZipFile(tmp_path / "d.docx", "w") as z:
        z.writestr("word/document.xml", "<w:document xmlns:w='x'/>")
    assert oe.check({"type": "file_opens", "path": "d.docx", "as": "ooxml"}, tmp_path)[0]
    (tmp_path / "mal.docx").write_bytes(b"no es un zip")
    assert not oe.check({"type": "file_opens", "path": "mal.docx", "as": "ooxml"}, tmp_path)[0]


def test_rutas_fuera_del_espacio_no_cuentan(tmp_path):
    ok, why = oe.check({"type": "file_exists", "path": "../../etc/passwd"}, tmp_path)
    assert not ok and "fuera" in why


def test_ensayos_repetidos_dan_variabilidad_reproducible(tmp_path):
    flaky = _case(sim={"policy": "flaky", "p": 0.5, "path": "informe.md", "content": "# Informe\nResumen"})
    a = oe.run_case(flaky, tmp_path / "a", trials=20, seed=7)
    b = oe.run_case(flaky, tmp_path / "b", trials=20, seed=7)
    assert a["pass_rate"] == b["pass_rate"]                                    # misma semilla, mismo resultado
    assert 0 < a["pass_rate"] < 1 and a["ci95"][0] < a["pass_rate"] < a["ci95"][1] and a["trials"] == 20
    c = oe.run_case(_case(), tmp_path / "c", trials=5, seed=1)
    assert c["pass_rate"] == 1.0 and c["ci95"][1] == 1.0


def test_informe_separa_simulado_de_real_y_guarda(tmp_path):
    rep = oe.evaluate(oe.load()[:3], trials=2, seed=3, source="simulated", workdir=tmp_path)
    assert rep["source"] == "simulated" and rep["note"] and "variability" in rep and rep["cases"]
    out = oe.save(rep, tmp_path / "res")
    assert out.name.startswith("outcome-sim-") and json.loads(out.read_text(encoding="utf-8"))["source"] == "simulated"
    real = dict(rep, source="real", model="m:1")
    assert oe.save(real, tmp_path / "res").name.startswith("outcome-live-m_1-")
    with pytest.raises(ValueError):
        oe.save(dict(rep, source="otra"), tmp_path / "res")


def test_revision_de_trayectorias_fallidas_las_agrupa(tmp_path):
    rep = oe.evaluate(oe.load(), trials=2, seed=5, source="simulated", workdir=tmp_path)
    rev = rep["failed_trajectories"]
    assert rev["by_cause"] and sum(rev["by_cause"].values()) == rev["total"]
    assert all(set(x) >= {"case", "cause", "tools"} for x in rev["examples"])
