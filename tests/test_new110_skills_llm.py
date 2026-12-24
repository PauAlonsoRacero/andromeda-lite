"""NEW-110: biblioteca config/skills/llm/ (uso de LLM por modelo) en el formato de NEW-111.
ACEPTAR: cada skill pasa NEW-112 (aquí: suites bien formadas y activación determinista; la calidad con modelo real va en el Mac);
el índice cargado no supera el presupuesto; cambiar de modelo selecciona su perfil; sin dato medido no se afirma capacidad."""
import json
import re
from pathlib import Path

from app.skills import lint, llm_profiles, spec
from app.skills.loader import SkillRegistry

ROOT = Path(__file__).resolve().parents[1]
LLM_DIR = ROOT / "config/skills/llm"
ESPERADAS = {"elegir-modelo-por-tarea", "preparar-contexto-largo", "tool-calling-con-modelo-pequeno", "salida-estructurada",
             "razonamiento-con-verificador", "resumir-sin-perder-estado", "delegar-a-modelo-pequeno"}
INDICE_TOKENS_POR_SKILL, INDICE_MAX_SKILLS = 100, 8            # presupuesto de la capa ⑤ (routes/agent.py: metadata_block)


def _todas_candidatas():
    reg = SkillRegistry(ROOT / "config/skills")
    reg.candidates = set(ESPERADAS)                            # como si todas hubieran pasado el gate
    reg.reload()
    return reg


def test_biblioteca_completa_estandar_y_con_plantilla():
    assert {p.name for p in LLM_DIR.iterdir() if (p / "SKILL.md").is_file()} == ESPERADAS
    for n in ESPERADAS:
        r = spec.parse_skill_file(LLM_DIR / n / "SKILL.md")
        assert r.ok and not r.skill["legacy"], (n, r.errors)
        assert 1 <= len(r.skill["description"]) <= 1024 and re.search(r"Úsala cuando", r.skill["description"])
        assert r.skill["metadata"].get("andromeda-model-profile") == "true"
        assert not lint.has_errors(lint.lint_folder(LLM_DIR / n, strict=True, plantilla=True)), n
    prov = json.loads((LLM_DIR / "PROCEDENCIA.json").read_text(encoding="utf-8"))["skills"]
    assert set(prov) == ESPERADAS and all(v["evaluacion_casos"] >= 17 and not v["ejecutable"] for v in prov.values())


def test_sin_datos_de_usuario_ni_del_equipo_concreto():
    patron = re.compile(r"hw_id|/Users/|/home/|@[a-z0-9-]+\.[a-z]{2,}|e05b3ae1482e|sessions/", re.I)
    for f in [*LLM_DIR.rglob("*.md"), LLM_DIR / "perfiles-modelos.json"]:
        assert not patron.search(f.read_text(encoding="utf-8")), f


def test_perfiles_solo_con_lo_medido():
    tele = json.loads((ROOT / "eval/results/telemetria-rapido-20261126.json").read_text(encoding="utf-8"))["modelos"]
    perf = json.loads((LLM_DIR / "perfiles-modelos.json").read_text(encoding="utf-8"))["modelos"]
    assert perf and set(perf) <= {m.lower() for m in tele}
    for nombre, p in perf.items():
        t = tele[p["modelo"]]
        assert p["clase"] == t["clase"]["clase"] and p["formato_herramientas"] == t["clase"]["modo"] and p["digest"] == t["digest"]
        for modo, h in p["herramientas"].items():
            assert h["tools"]["k"] == t["clase"]["medidas"][modo]["tools"]["k"]
        assert p["contexto_efectivo"] == llm_profiles.NO_MEDIDO           # el banco no mide contexto efectivo: no se afirma
    assert llm_profiles.build_from_results(ROOT / "eval/results") == json.loads((LLM_DIR / "perfiles-modelos.json").read_text(encoding="utf-8"))


def test_cambiar_de_modelo_selecciona_su_perfil(monkeypatch):
    monkeypatch.setattr(llm_profiles, "_local", lambda m: None)            # solo el banco del repo (sin la sonda de este equipo)
    reg = _todas_candidatas()
    sk = reg.get("tool-calling-con-modelo-pequeno")
    a, _ = reg.body_for(sk, model="gemma4:12b")
    b, _ = reg.body_for(sk, model="phi3.5:3.8b")
    sin, _ = reg.body_for(sk)
    assert sin.endswith(sk.body) and "assets/casos.json" in sin and a.startswith(sin) and b.startswith(sin) and a != b
    assert "Perfil del modelo activo: gemma4:12b" in a and "Clase: adaptado" in a
    assert "Perfil del modelo activo: phi3.5:3.8b" in b and "Clase: compatible" in b
    assert "Contexto efectivo: no medido" in a
    x, _ = reg.body_for(sk, model="modelo-inventado:1b")
    assert "No medido en el banco" in x and "%" not in x.split("Perfil del modelo activo")[1]


def test_use_skill_usa_el_modelo_activo(monkeypatch, tmp_path):
    monkeypatch.setattr(llm_profiles, "_local", lambda m: None)
    from app.agent.skill_tools import register_skill_tools
    from app.agent.tools import ToolContext, ToolRegistry
    from app.core.workspace import Workspace
    reg = _todas_candidatas()
    tools = ToolRegistry()
    register_skill_tools(tools)
    out = tools.call("use_skill", {"name": "salida-estructurada"},
                     ToolContext(workspace=Workspace(tmp_path), extra={"skill_registry": reg, "skill_model": "flint:40b"}))
    assert "Perfil del modelo activo: flint:40b" in out


def test_indice_dentro_del_presupuesto():
    reg = _todas_candidatas()
    for n in ESPERADAS:
        linea = f"- {n}: {reg.get(n).description}"
        assert spec.est_tokens(linea) <= INDICE_TOKENS_POR_SKILL, n
    texto, _ = reg.metadata_block("", max_skills=INDICE_MAX_SKILLS, tokens_per_skill=INDICE_TOKENS_POR_SKILL)
    assert spec.est_tokens(texto) <= INDICE_MAX_SKILLS * INDICE_TOKENS_POR_SKILL + 30
    # añadir el perfil (nivel 2) no toca el índice (nivel 1)
    assert "Perfil del modelo" not in texto


def test_activacion_determinista_de_cada_skill_con_el_router():
    from eval import skills_gate as g
    for n in sorted(ESPERADAS):
        reg = SkillRegistry(ROOT / "config/skills")
        reg.candidates = {n}
        reg.reload()
        act, _ = g.load_suites(n)
        r = g.activation_suite(reg, n, act, g.RouterReader(reg))
        assert r["train"]["ok"] and r["validation"]["ok"], (n, r["train"]["accuracy"], r["validation"]["accuracy"])
