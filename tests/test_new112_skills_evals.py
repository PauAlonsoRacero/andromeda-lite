"""NEW-112: evals de skills (activación + calidad) y gate.
ACEPTAR: mismo caso con/sin skill y versión previa; un parche que baja la activación o la calidad se rechaza; resultados con semilla y
modelo registrados; no se ajustan consultas de validación para aprobar. Activación = la traza muestra la lectura COMPLETA del SKILL.md."""
import json
from pathlib import Path

import pytest

from app.skills import policy
from app.skills.loader import SkillRegistry
from eval import skills_gate as g

ROOT = Path(__file__).resolve().parents[1]
LLM = sorted(p.name for p in (ROOT / "config/skills/llm").iterdir() if (p / "SKILL.md").is_file())


def _skill(base: Path, sid: str, desc: str, body: str, trig: str = "") -> None:
    d = base / sid
    d.mkdir(parents=True, exist_ok=True)
    meta = f"metadata:\n  andromeda-triggers: {trig}\n" if trig else ""
    (d / "SKILL.md").write_text(f"---\nname: {sid}\ndescription: {desc}\nlicense: MIT\n{meta}---\n{body}", encoding="utf-8")


@pytest.fixture
def reg(tmp_path):
    base = tmp_path / "skills"
    _skill(base, "actas", "Resume actas de reuniones. Úsala cuando pidan resumir un acta.", "1. Lee el acta.\n2. Resume ACTA-OK.\n",
           "acta actas reunion reunión resumir")
    _skill(base, "facturas", "Extrae importes de facturas. Úsala cuando pidan importes de facturas.", "1. Busca el importe.\n",
           "factura facturas importe importes")
    r = SkillRegistry(base)
    r.reload()
    return r


ACT = {"train": [{"query": "resume el acta de la reunión de ayer", "should_activate": True},
                 {"query": "extrae los importes de las facturas de marzo", "should_activate": False}],
       "validation": [{"query": "resumir actas de la reunión del lunes", "should_activate": True},
                      {"query": "escribe un poema sobre el otoño", "should_activate": False}]}
CAL = {"evals": [{"id": "a1", "prompt": "Resume: se aprobó el presupuesto.", "expected_output": "ACTA-OK",
                  "assertions": [{"type": "contains", "value": "ACTA-OK"}]}]}


def test_suites_de_la_biblioteca_llm_bien_formadas_y_validacion_congelada():
    lock = g.read_lock()
    for sk in LLM:
        act, cal = g.load_suites(sk)
        assert g.validate_suites(act, cal) == [], sk
        assert 16 <= len(act["train"]) + len(act["validation"]) <= 24
        assert lock.get(sk) == g.validation_sha(act), f"{sk}: validación cambiada sin --relock"


def test_activa_solo_si_la_traza_muestra_el_skill_md_completo(reg):
    body = reg.get("actas").body
    completo = {"type": "skill_load", "id": "actas", "text": f"[Skill: actas]\n{body}"}
    recortado = {"type": "skill_load", "id": "actas", "text": body[:10] + "\n[El cuerpo de la skill «actas» se ha recortado]"}
    assert g.read_complete(reg, "actas", completo)
    assert not g.read_complete(reg, "actas", recortado)
    assert not g.read_complete(reg, "actas", {"type": "skill_refused", "id": "actas"})

    class SoloNombre:                                     # «menciona» la skill pero no la lee: no cuenta como activada
        name, real = "parcial", False

        def run(self, q):
            return [{"type": "skill_load", "id": "actas", "text": "[Skill: actas]"}] if "acta" in q else []
    r = g.activation_suite(reg, "actas", ACT, SoloNombre())
    assert r["train"]["tp"] == 0 and r["train"]["cases"][0]["partial_read"] is True


def test_lector_router_real_usa_use_skill_y_mide_train_y_validacion(reg):
    r = g.activation_suite(reg, "actas", ACT, g.RouterReader(reg))
    assert r["train"]["ok"] and r["validation"]["ok"] and r["train"]["accuracy"] == 1.0
    assert r["train"]["cases"][0]["trace"][0]["type"] == "skill_load" and r["validation_sha"] == g.validation_sha(ACT)


def _modelo(usa_skill: bool):
    return g.SimModel(lambda msgs, seed: ("ACTA-OK" if usa_skill and "ACTA-OK" in msgs[0]["content"] else "resumen sin formato"),
                      "sim-det")


def test_calidad_mismo_caso_con_sin_y_version_previa_con_semilla_y_modelo(reg):
    q = g.quality_suite(reg.get("actas").body, CAL, _modelo(True), seed=7, previous_body="1. Resume sin marca.\n")
    assert set(q["configs"]) == {"con_skill", "sin_skill", "version_previa"} and q["seed"] == 7 and q["model"] == "sim-det"
    ids = {(c["config"], c["id"]) for c in q["cases"]}
    assert ids == {("con_skill", "a1"), ("sin_skill", "a1"), ("version_previa", "a1")}
    con, sin = q["configs"]["con_skill"], q["configs"]["sin_skill"]
    assert con["acierto"] == 1.0 and sin["acierto"] == 0.0 and {"finalizacion", "tokens_medios", "segundos_medios"} <= set(con)


def test_run_registra_semilla_modelo_lector_y_sha(reg, tmp_path, monkeypatch):
    d = Path(reg.get("actas").path).parent / "evals"
    d.mkdir()
    act = {"train": [{"query": f"resume el acta número {i} de la reunión", "should_activate": True} for i in range(6)]
           + [{"query": f"extrae importes de la factura {i}", "should_activate": False} for i in range(5)],
           "validation": [{"query": f"resumir actas de la reunión semanal {i}", "should_activate": True} for i in range(4)]
           + [{"query": f"poema sobre el otoño número {i}", "should_activate": False} for i in range(4)]}
    (d / "activacion.json").write_text(json.dumps(act), encoding="utf-8")
    (d / "evals.json").write_text(json.dumps(CAL), encoding="utf-8")
    monkeypatch.setattr(g, "LOCK", tmp_path / "lock.json")
    res = g.run("actas", reg, g.RouterReader(reg), _modelo(True), seed=3)
    assert res["seed"] == 3 and res["model"] == "sim-det" and res["reader"] == "router" and len(res["sha256"]) == 64
    assert res["gate"]["passed"], res["gate"] and res["real"] is False          # simulado: aprueba la mecánica, no activa nada


def _act(acc_tr=1.0, acc_va=1.0, sha="v"):
    return {"train": {"ok": acc_tr >= g.UMBRAL_ACTIVACION, "accuracy": acc_tr},
            "validation": {"ok": acc_va >= g.UMBRAL_ACTIVACION, "accuracy": acc_va}, "validation_sha": sha}


def _cal(con, sin, previa=None):
    cf = {"con_skill": {"acierto": con, "finalizacion": 1.0}, "sin_skill": {"acierto": sin, "finalizacion": 1.0}}
    if previa is not None:
        cf["version_previa"] = {"acierto": previa, "finalizacion": 1.0}
    return {"configs": cf}


def test_gate_rechaza_parches_que_bajan_activacion_o_calidad_y_validacion_ajustada():
    assert g.gate(_act(), _cal(0.9, 0.5), locked_sha="v")["passed"]
    assert not g.gate(_act(acc_va=0.7), _cal(0.9, 0.5))["passed"]                                   # activación insuficiente
    assert not g.gate(_act(), _cal(0.4, 0.5))["passed"]                                             # peor que sin skill
    assert not g.gate(_act(), _cal(0.8, 0.5, previa=0.9))["passed"]                                 # peor que la versión previa
    previo = {"activation": {"validation": {"accuracy": 1.0}}, "quality": {"configs": {"con_skill": {"acierto": 0.9}}}}
    r = g.gate(_act(acc_va=0.875), _cal(0.9, 0.5), previous=previo)
    assert not r["passed"] and any("baja la validación" in m for m in r["reasons"])
    assert not g.gate(_act(), _cal(0.8, 0.5), previous=previo)["passed"]                           # baja la calidad registrada
    r = g.gate(_act(sha="otra"), _cal(0.9, 0.5), locked_sha="v")
    assert not r["passed"] and any("validación cambiaron" in m for m in r["reasons"])


def test_skill_nueva_de_fabrica_no_se_activa_sin_gate_real():
    reg = SkillRegistry(ROOT / "config/skills")
    for sk in LLM:
        s = reg.get(sk)
        assert s is not None and s.metadata.get("andromeda-review") == "pending", sk
        assert policy.invocation(s) == "user" and policy.user_may_invoke(s)          # /nombre sí; sola no
    assert not (ROOT / "config/skills/llm/gate.json").exists()                     # no hay gate real registrado en este repo


def test_gate_real_registrado_con_otro_sha_no_activa(tmp_path):
    import shutil
    base = tmp_path / "skills"
    shutil.copytree(ROOT / "config/skills/llm", base / "llm")
    from app.skills.loader import file_sha, write_gate
    sk = LLM[0]
    write_gate(base / "llm", sk, {"passed": True, "sha256": "0" * 64})
    assert SkillRegistry(base).get(sk).metadata.get("andromeda-review") == "pending"
    write_gate(base / "llm", sk, {"passed": True, "sha256": file_sha(base / "llm" / sk / "SKILL.md")})
    assert policy.model_may_invoke(SkillRegistry(base).get(sk))


def test_cli_record_exige_modelo_real(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(g, "RESULTS", tmp_path)
    rc = g.main(["--skill", LLM[0], "--record"])
    assert rc == 2 and "exige lector y modelo reales" in capsys.readouterr().out
