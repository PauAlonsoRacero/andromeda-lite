"""Skills y plugins, ronda 2 (01-dic): 6 skills adaptadas más en config/skills/adaptadas/ y 3 plugins de fábrica con gate
(sysadmin-ciberseguridad, mlops-datos, estudio-asir) con 17 skills (12 adaptadas de MIT + 8 propias en total entre las dos rondas).

Comprueba: carga y lint estricto con plantilla; sin enlaces, scripts ni red; solo herramientas reales; atribución (NOTICE.md +
PROCEDENCIA.json) y autoría de las propias; pendientes hasta gate (también dentro de un plugin activo); suites con validación
congelada; activación determinista con TODAS las candidatas a la vez sin falsos positivos ni romper las de siempre; plugins que
cargan, agrupan, vienen desactivados y sin conectores ni CLI; y las mejoras hechas al catálogo existente.
"""
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

from app import plugins as P
from app.skills import lint, policy, spec
from app.skills.loader import SkillRegistry, file_sha, write_gate
from app.skills.plugin_spec import validate_plugin

ROOT = Path(__file__).resolve().parents[1]
CFG = ROOT / "config/skills"
ADAP = CFG / "adaptadas"
PLUG = ROOT / "config/plugins"
EVALS = ROOT / "eval/skills"
NUEVAS_ADAP = {"de-idea-a-diseno", "plan-de-implementacion", "responder-a-revision", "ramas-y-worktrees",
               "auditoria-de-documentacion", "plan-de-proyecto"}
# 01-dic (ronda 3, enfoque empresa): `estudio-asir` se retiró (sus skills se reescribieron en otros plugins, ver
# tests/test_skills_empresa_01dic.py) y rgpd-lopdgdd y ens-cumplimiento pasaron a `gobierno-it-y-cumplimiento`.
# Aquí solo se comprueban las skills de la ronda 2 que siguen existiendo; los plugins pueden tener además otras (ronda 3).
PLUGINS = {
    "sysadmin-ciberseguridad": {"docker-y-compose", "kubernetes-basico", "respuesta-incidente-seguridad",
                                "hardening-linux", "redes-y-firewall"},
    "gobierno-it-y-cumplimiento": {"rgpd-lopdgdd", "ens-cumplimiento"},
    "mlops-datos": {"analisis-estadistico", "pipeline-de-datos", "seguimiento-de-experimentos", "evaluacion-de-modelos",
                    "evals-de-prompts"},
}
PROPIAS = {"hardening-linux", "redes-y-firewall", "ens-cumplimiento", "seguimiento-de-experimentos"}
EN_PLUGIN = {s: p for p, ss in PLUGINS.items() for s in ss}
TODAS = sorted(NUEVAS_ADAP | set(EN_PLUGIN))
PERMISIVAS = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "CC0-1.0"}
NO_HERRAMIENTAS = set()      # identificadores entre comillas invertidas que no son herramientas (ninguno hoy)


def _dir(sid: str) -> Path:
    return ADAP / sid if sid in NUEVAS_ADAP else PLUG / EN_PLUGIN[sid] / "skills" / sid


def _plugin_dirs():
    return [(p / "skills", p.name) for p in sorted(PLUG.iterdir()) if p.name != "claude" and (p / "skills").is_dir()]


def _ids(d: Path) -> set[str]:
    return {p.name for p in d.iterdir() if (p / "SKILL.md").is_file()}


def _registro(plugins: bool = True, todas: bool = True) -> SkillRegistry:
    reg = SkillRegistry(CFG)
    if todas:                                         # como si TODAS las pendientes hubieran pasado el gate a la vez
        reg.candidates = _ids(ADAP) | _ids(CFG / "llm") | set(EN_PLUGIN)
    if plugins:
        reg.set_extra_dirs(_plugin_dirs())
    reg.reload()
    return reg


def _herramientas_reales() -> set[str]:
    from app.agent.permission_matrix import registro_completo
    from app.agent.skill_tools import register_skill_tools
    from app.agent.tools import ToolRegistry
    r = ToolRegistry()
    register_skill_tools(r)
    return set(registro_completo()._tools) | set(r._tools)


def test_inventario_y_ubicacion():
    assert NUEVAS_ADAP <= _ids(ADAP)
    for p, ss in PLUGINS.items():
        assert ss <= _ids(PLUG / p / "skills"), p
    assert len(TODAS) == 18 and not (NUEVAS_ADAP & set(EN_PLUGIN))
    todos = [*_ids(CFG), *_ids(ADAP), *_ids(CFG / "llm"), *[s for d, _ in _plugin_dirs() for s in _ids(d)]]
    assert len(todos) == len(set(todos)), "ids de skill únicos en todo el catálogo propio"


@pytest.mark.parametrize("sid", TODAS)
def test_carga_y_lint_estricto(sid):
    r = spec.parse_skill_file(_dir(sid) / "SKILL.md")
    assert r.ok and not r.skill["legacy"] and not r.warnings, (sid, r.errors, r.warnings)
    sk = r.skill
    assert re.search(r"Úsala (cuando|antes)", sk["description"]) and len(sk["description"]) <= 1024
    assert lint.lint_folder(_dir(sid), strict=True, plantilla=True) == []
    assert 380 <= spec.est_tokens(sk["body"]) <= 620 <= lint.BODY_TOKENS_WARN       # ~400–570 tokens: cabe en modelos pequeños
    assert "## Ejemplo" in sk["body"] and sk["metadata"].get("andromeda-display-name")
    assert len(sk["triggers"].split()) >= 10 and sk["metadata"].get("andromeda-invocation") == "both"


@pytest.mark.parametrize("sid", TODAS)
def test_sin_enlaces_ni_scripts_ni_red(sid):
    d = _dir(sid)
    archivos = list(d.rglob("*"))
    assert not any(p.is_symlink() for p in [d, *archivos])
    assert {p.relative_to(d).as_posix() for p in archivos if p.is_file()} == {"SKILL.md", "assets/casos.json", "references/criterio.md"}, "solo instrucciones y recursos de datos, sin scripts"
    raw = (d / "SKILL.md").read_text(encoding="utf-8")
    assert not re.search(r"https?://|www\.", raw) and "!`" not in raw
    sk = _registro().get(sid)
    assert sk.metadata.get("andromeda-network") == "none"
    assert policy.network(sk) == [] and policy.effective_network(sk) == []
    assert not {"fetch_url", "web_search"} & set(sk.allowed_tools)


def test_solo_herramientas_que_existen():
    reales = _herramientas_reales()
    for sid in TODAS:
        sk = spec.parse_skill_file(_dir(sid) / "SKILL.md").skill
        assert sk["allowed_tools"] and set(sk["allowed_tools"]) <= reales, (sid, set(sk["allowed_tools"]) - reales)
        for tok in re.findall(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`", sk["body"]):
            assert tok in reales or tok in NO_HERRAMIENTAS, (sid, tok)
            assert tok in sk["allowed_tools"], f"{sid}: usa `{tok}` sin declararlo en allowed-tools"
    # Permisos mínimos: ninguna de las nuevas pide red, borrar, mover ni subagentes.
    prohibidas = {"fetch_url", "web_search", "delete", "move", "subagent_run", "apply_patch"}
    assert not any(prohibidas & set(spec.parse_skill_file(_dir(s) / "SKILL.md").skill["allowed_tools"]) for s in TODAS)


def test_atribucion_autoria_y_procedencia():
    sys.path.insert(0, str(ROOT / "scripts"))
    import skills_catalog as sc
    notice_adap = (ADAP / "NOTICE.md").read_text(encoding="utf-8")
    for sid in TODAS:
        sk = spec.parse_skill_file(_dir(sid) / "SKILL.md").skill
        m = sk["metadata"]
        assert sk["license"] in PERMISIVAS
        notice = notice_adap if sid in NUEVAS_ADAP else (PLUG / EN_PLUGIN[sid] / "NOTICE.md").read_text(encoding="utf-8")
        assert sid in notice
        if sid in PROPIAS:
            assert "upstream-repo" not in m and m.get("andromeda-authorship", "").startswith("propia")
        else:
            assert m["upstream-license"] in PERMISIVAS and re.fullmatch(r"[0-9a-f]{40}", m["upstream-commit"])
            assert m["upstream-path"] and m["upstream-author"] and "no es copia literal" in m["upstream-adaptation"]
            assert f"https://github.com/{m['upstream-repo']}" in notice and m["upstream-commit"] in notice
            assert "Permission is hereby granted" in notice
    prov = json.loads((ADAP / "PROCEDENCIA.json").read_text(encoding="utf-8"))
    assert NUEVAS_ADAP <= set(prov["skills"]) and sc.adaptadas_ok(sc.build_adaptadas()) == []
    for p, ss in PLUGINS.items():
        d = PLUG / p
        pd = sc.build_plugin(d)
        assert ss <= set(pd["skills"]) and sc.plugin_ok(pd) == []
        assert json.loads((d / "PROCEDENCIA.json").read_text(encoding="utf-8")) == pd
        for sid, v in pd["skills"].items():
            if sid not in EN_PLUGIN:
                continue                                  # ronda 3: las comprueba test_skills_empresa_01dic.py
            assert v["sha256"] == file_sha(d / "skills" / sid / "SKILL.md") and v["evaluacion_casos"] >= 19
            assert v["origen"] == ("andromeda" if sid in PROPIAS else "externa-adaptada")
    assert set(PLUGINS) <= {d.name for d in sc.plugins_con_gate()}
    cat = (ROOT / "docs/catalogo-skills.md").read_text(encoding="utf-8")
    assert all(f"`{s}`" in cat for s in TODAS)


def test_pendientes_hasta_gate_tambien_en_plugin_activo(tmp_path):
    reg = _registro(plugins=True, todas=False)
    for sid in TODAS:
        sk = reg.get(sid)
        assert sk.metadata.get("andromeda-review") == "pending" and not policy.model_may_invoke(sk), sid
        assert reg.resolve(f"/{sid} hola")[0].id == sid
    assert reg.match("Revisa este Dockerfile, la imagen pesa 1,2 GB", k=1) == []
    # Los plugins SIN gate.json siguen como antes (activos = se activan solos).
    assert "andromeda-review" not in reg.get("runbook").metadata and policy.model_may_invoke(reg.get("runbook"))
    # Un gate real aprobado para ESTE SKILL.md la activa; otro SKILL.md lo invalida.
    base = tmp_path / "plugins" / "sysadmin-ciberseguridad"
    shutil.copytree(PLUG / "sysadmin-ciberseguridad", base)
    md = base / "skills" / "hardening-linux" / "SKILL.md"
    write_gate(base / "skills", "hardening-linux", {"passed": True, "sha256": file_sha(md), "model": "ollama:x"})
    r2 = SkillRegistry(CFG)
    r2.set_extra_dirs([(base / "skills", "sysadmin-ciberseguridad")])
    sk = r2.get("hardening-linux")
    assert "andromeda-review" not in sk.metadata and policy.model_may_invoke(sk)
    assert r2.get("pentesting-etico") is None
    assert r2.get("docker-y-compose").metadata.get("andromeda-review") == "pending"
    md.write_text(md.read_text(encoding="utf-8") + "\nCambio.\n", encoding="utf-8")
    r2.reload()
    assert r2.get("hardening-linux").metadata.get("andromeda-review") == "pending"


@pytest.mark.parametrize("sid", TODAS)
def test_suites_y_validacion_congelada(sid):
    from eval import skills_gate as g
    act, cal = g.load_suites(sid)
    assert g.validate_suites(act, cal) == []
    assert sum(c["should_activate"] for c in act["train"] + act["validation"]) == 10
    assert len(act["train"] + act["validation"]) == 19 and len(cal["evals"]) >= 2
    assert g.read_lock().get(sid) == g.validation_sha(act)


@pytest.mark.parametrize("plugins", [True, False])
def test_activacion_con_todas_las_candidatas(plugins):
    """Router REAL + use_skill REAL con TODAS las candidatas (ronda 1, ronda 2, llm/) y todos los plugins propios activos."""
    from eval import skills_gate as g
    reg = _registro(plugins=plugins)
    lector = g.RouterReader(reg)
    for sid in TODAS:
        if not plugins and sid in EN_PLUGIN:
            continue
        act, _ = g.load_suites(sid)
        res = g.activation_suite(reg, sid, act, lector)
        for split in ("train", "validation"):
            mal = [c["query"] for c in res[split]["cases"] if c["activated"] != c["should_activate"]]
            assert res[split]["accuracy"] == 1.0 and res[split]["fp"] == 0, (plugins, sid, split, mal)
    for sid in sorted(_ids(ADAP) - NUEVAS_ADAP):                    # ronda 1: como en su test, sin falsos positivos
        act, _ = g.load_suites(sid)
        res = g.activation_suite(reg, sid, act, lector)
        assert all(res[s]["ok"] and res[s]["fp"] == 0 for s in ("train", "validation")), (plugins, sid)


@pytest.mark.parametrize("plugins", [True, False])
def test_las_de_siempre_siguen_al_100(plugins):
    from app.skills.evaluate import activation, load
    reg = _registro(plugins=plugins)
    for f in sorted(EVALS.glob("*.jsonl")):
        r = activation(reg, f.stem, load(f.stem))
        assert r["activacion_correcta"] == 1.0, (plugins, f.stem, r)


def test_gate_cli_con_plugin(tmp_path, monkeypatch):
    from eval import skills_gate as g
    monkeypatch.setattr(g, "RESULTS", tmp_path)
    assert g.main(["--skill", "hardening-linux", "--plugin", "sysadmin-ciberseguridad", "--reader", "router"]) == 1
    res = json.loads(next(tmp_path.glob("skills-gate-hardening-linux-*.json")).read_text(encoding="utf-8"))
    assert res["activation"]["train"]["accuracy"] == 1.0 and res["activation"]["validation"]["accuracy"] == 1.0
    assert res["gate"]["reasons"] == ["calidad: sin modelo: suite de calidad no ejecutada"] and res["real"] is False


def test_plugins_cargan_agrupan_y_vienen_apagados(tmp_path):
    cat = {p["id"]: p for p in P.catalog(PLUG)}
    assert not P.catalog_errors()
    for pid, ss in PLUGINS.items():
        p = cat[pid]
        assert ss <= set(p["skills"]) and p["format"] == "andromeda"
        assert p["default_enabled"] is False and p["connectors"] == [] and p["cli"] == []
        v = validate_plugin(PLUG / pid)
        assert v["ok"] and v["format"] == "andromeda" and not v["errors"] and not v["warnings"], v
        assert all(r["ok"] and not r["warnings"] for r in v["skills"].values())
        assert json.loads((PLUG / pid / "skills" / "gate.json").read_text(encoding="utf-8")) == {}
    datos = tmp_path / "datos"
    assert not {d[1] for d in P.enabled_skill_dirs(PLUG, datos)} & set(PLUGINS)      # apagados por defecto
    P.save_state(datos, {"mlops-datos": {"enabled": True}})
    act = {d[1]: d for d in P.enabled_skill_dirs(PLUG, datos)}
    assert "mlops-datos" in act and "sysadmin-ciberseguridad" not in act
    reg = SkillRegistry(CFG)
    reg.set_extra_dirs([d for d in P.enabled_skill_dirs(PLUG, datos)])
    assert {s for s in PLUGINS["mlops-datos"] if reg.get(s) and reg.get(s).plugin == "mlops-datos"} == PLUGINS["mlops-datos"]
    assert reg.get("pentesting-etico") is None


def test_mejoras_en_el_catalogo_existente():
    # Plugins propios: ninguna descripción repite la misma frase (antes, «Úsala cuando…» aparecía dos veces en 22 skills).
    for md in PLUG.glob("*/skills/*/SKILL.md"):
        if md.parts[-4] == "claude":
            continue
        d = spec.parse_skill_file(md).skill["description"]
        frases = [f for f in re.split(r"(?<=\.) ", d) if f]
        assert len(frases) == len(set(frases)), md.parent.name
        assert lint.lint_folder(md.parent, strict=True, plantilla=True) == [], md.parent.name
    trig = lambda p: spec.parse_skill_file(p).skill["triggers"].lower().split()           # noqa: E731
    assert "pentest" not in trig(PLUG / "ingenieria/skills/revision-seguridad/SKILL.md")           # → pentesting-etico
    assert "docker" not in trig(PLUG / "operaciones/skills/salud-de-servicios/SKILL.md")           # → docker-y-compose
    assert "principiantes" in trig(CFG / "learning/SKILL.md")                                     # «¿Qué es JSON? Explícamelo…»
    dbg = spec.parse_skill_file(CFG / "debugging/SKILL.md").skill
    assert "sin causa raíz no hay arreglo" in dbg["body"] and "tres arreglos" in dbg["body"] and "## Ejemplo" in dbg["body"]
    fl = spec.parse_skill_file(CFG / "flashcards-y-test/SKILL.md").skill
    assert "distractor más tentador" in fl["body"]
