"""15-dic: el orquestador PROPONE activar/instalar lo que no está activo (plugin apagado, conector MCP del catálogo, skill «/nombre»)
y explica por qué una skill se activa o no. Nada se instala sin la persona; nada del mensaje se guarda; incógnito no escribe."""
import json
from pathlib import Path

import pytest

from app.capabilities import install_suggest as isg
from app.skills.loader import SkillRegistry
from app.skills.router import near_hint, route

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _limpia(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_SUGGEST_INSTALL", raising=False)
    isg.reset_memory()
    yield
    isg.reset_memory()


def _claude_plugin(base: Path, pid: str, desc: str, *, skills=(), quarantine=False, mcp=None):
    d = base / "claude" / pid
    (d / ".claude-plugin").mkdir(parents=True)
    (d / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": pid, "displayName": pid.title(), "description": desc}), encoding="utf-8")
    (d / ".claude-plugin" / "andromeda.json").write_text(json.dumps({"quarantine": True} if quarantine else {}), encoding="utf-8")
    for s, sd in skills:
        (d / "skills" / s).mkdir(parents=True)
        (d / "skills" / s / "SKILL.md").write_text(f"---\nname: {s}\ndescription: {sd}\n---\n1. a\n", encoding="utf-8")
    if mcp:
        (d / ".mcp.json").write_text(json.dumps({"mcpServers": {m: {"command": "x"} for m in mcp}}), encoding="utf-8")
    return d


def _mcp(eid, name, domains=("mcp.notion.com",), **kw):
    return {"id": eid, "name": name, "publisher": "p", "display_publisher": "p", "description": kw.get("description", ""),
            "network": {"mode": "allowlist", "domains": list(domains)}, "requires_key": kw.get("keys", []),
            "warnings": kw.get("warnings", []), "lookalike_of": kw.get("lookalike_of", []), "source": "src", "command": ["npx", "-y", "a@1"]}


def _mcp_cands(entries):
    return isg.mcp_candidates(entries=entries, installed=set())


# ── detección ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_mencion_exacta_propone_el_conector_y_dice_por_que():
    c = _mcp_cands([_mcp("claude-directory/notion", "Notion"), _mcp("claude-directory/linear", "Linear", ("mcp.linear.app",))])
    r = isg.detect("resume mis notas de Notion de esta semana", c)
    assert [x.ref for x in r] == ["src::claude-directory/notion"]
    assert r[0].action == "review" and r[0].why["named"] == "notion" and r[0].domains == ["mcp.notion.com"]


def test_saludo_o_mensaje_sin_relacion_no_propone_nada():
    c = _mcp_cands([_mcp("claude-directory/notion", "Notion")])
    assert isg.detect("hola, ¿qué tal?", c) == []
    assert isg.detect("explícame la fotosíntesis", c) == []


def test_lo_instalado_que_ya_encaja_gana_al_candidato():
    c = _mcp_cands([_mcp("claude-directory/notion", "Notion")])
    assert isg.detect("notas de Notion", c, installed_best=4) == []
    assert isg.detect("notas de Notion", c, installed_best=0)


def test_dominio_visitado_por_la_tarea_es_senal():
    c = _mcp_cands([_mcp("claude-directory/hubspot", "HubSpot", ("mcp.hubspot.com",))])
    r = isg.detect("", c, hosts=["api.hubspot.com"])
    assert r and r[0].why["host"] == "api.hubspot.com"
    act = isg.activity_from_events([{"type": "tool", "name": "web_fetch", "args": {"url": "https://api.hubspot.com/x?y=1"}, "ok": True},
                                    {"type": "tool", "name": "hubspot_list", "args": {}, "ok": False, "result": "la herramienta no existe"}])
    assert act == {"hosts": ["api.hubspot.com"], "missing_tools": ["hubspot_list"]}


def test_homonimos_avisos_y_red_abierta_nunca_se_proponen():
    c = _mcp_cands([_mcp("x/notion", "Notion", lookalike_of=["y/notion"]),
                    _mcp("x/notionn", "Notionn", warnings=["pide red abierta: …"]),
                    {**_mcp("x/notio", "Notio"), "network": {"mode": "open", "domains": []}}])
    assert c == []
    lic = _mcp_cands([_mcp("x/notion", "Notion", warnings=["licencia no declarada"])])
    assert lic and lic[0].warning == "licencia no declarada"          # se muestra, no se oculta


def test_empate_sin_nombre_ni_dominio_no_se_adivina():
    a = isg.Candidate("plugin", "a", "Alfa", "facturas proveedores trimestre", "")
    b = isg.Candidate("plugin", "b", "Beta", "facturas proveedores trimestre", "")
    assert isg.detect("facturas de proveedores del trimestre", [a, b]) == []


def test_plugins_apagados_si_encendidos_y_en_cuarentena_no(tmp_path):
    _claude_plugin(tmp_path, "github", "Work with GitHub issues and pull requests")
    _claude_plugin(tmp_path, "gitlab", "GitLab merge requests", quarantine=True)
    _claude_plugin(tmp_path, "slack", "Slack messages")
    (tmp_path / "plugins_state.json").write_text(json.dumps({"slack": {"enabled": True, "modes": ["chat", "code"]}}), encoding="utf-8")
    ids = {c.ref for c in isg.plugin_candidates(tmp_path, tmp_path)}
    assert ids == {"github"}
    r = isg.detect("revisa las issues abiertas de mi repo en GitHub", isg.plugin_candidates(tmp_path, tmp_path))
    assert r[0].ref == "github" and r[0].action == "enable"


def test_skill_que_solo_lanza_la_persona_se_propone_como_barra():
    reg = SkillRegistry(ROOT / "config/skills")
    cand = isg.skill_candidates(reg)
    from app.skills import policy
    assert cand and all(not policy.model_may_invoke(reg.get(c.ref)) for c in cand)
    c0 = cand[0]
    r = isg.detect(" ".join([c0.name.replace("-", " "), c0.description, c0.keywords]), [c0])
    assert r and r[0].action == "use" and r[0].ref == c0.ref


# ── límites, respuestas y privacidad ──────────────────────────────────────────────────────────────────────────────
def test_una_por_turno_dos_por_conversacion_y_nunca_repite(tmp_path, monkeypatch):
    entries = [_mcp("claude-directory/notion", "Notion"), _mcp("claude-directory/linear", "Linear", ("mcp.linear.app",)),
               _mcp("claude-directory/asana", "Asana", ("mcp.asana.com",))]
    _c = _mcp_cands(entries)
    monkeypatch.setattr(isg, "mcp_candidates", lambda: _c)
    kw = dict(conv="c1", data_dir=tmp_path, plugins_dir=None, kinds=("mcp",))
    a = isg.suggest_for_turn(query="notas de Notion", **kw)
    assert a.ref.endswith("notion")
    assert isg.suggest_for_turn(query="notas de Notion", **kw) is None             # ya mostrada: no se repite…
    b = isg.suggest_for_turn(query="tareas de Linear", **kw)
    assert b is not None and b.ref.endswith("linear")
    assert isg.suggest_for_turn(query="proyecto en Asana", **kw) is None           # …y como mucho dos por conversación
    assert isg.suggest_for_turn(query="proyecto en Asana", **{**kw, "conv": "c2"}).ref.endswith("asana")


def test_no_volver_a_sugerir_guarda_solo_el_id_y_apagar_funciona(tmp_path, monkeypatch):
    _c = _mcp_cands([_mcp("claude-directory/notion", "Notion")])
    monkeypatch.setattr(isg, "mcp_candidates", lambda: _c)
    st = isg.SuggestStore(tmp_path)
    st.answer("c1", "mcp:src::claude-directory/notion", "never")
    texto = (tmp_path / isg.FILE).read_text(encoding="utf-8")
    assert "Notion" not in texto and "notas" not in texto and "claude-directory/notion" in texto
    assert isg.suggest_for_turn(query="mis notas de Notion", conv="otra", data_dir=tmp_path, plugins_dir=None, kinds=("mcp",)) is None
    st.forget_never()
    st.set_off(True)
    assert isg.suggest_for_turn(query="mis notas de Notion", conv="otra2", data_dir=tmp_path, plugins_dir=None, kinds=("mcp",)) is None
    st.set_off(False)
    monkeypatch.setenv("ANDROMEDA_SUGGEST_INSTALL", "0")
    assert isg.suggest_for_turn(query="mis notas de Notion", conv="otra3", data_dir=tmp_path, plugins_dir=None, kinds=("mcp",)) is None
    with pytest.raises(ValueError):
        st.answer("c1", "../../etc", "never")
    with pytest.raises(ValueError):
        st.answer("c1", "mcp:x", "instalar-ya")


def test_incognito_no_escribe_nada(tmp_path, monkeypatch):
    _c = _mcp_cands([_mcp("claude-directory/notion", "Notion")])
    monkeypatch.setattr(isg, "mcp_candidates", lambda: _c)
    s = isg.suggest_for_turn(query="mis notas de Notion", conv="inc", data_dir=tmp_path, plugins_dir=None, kinds=("mcp",), incognito=True)
    assert s is not None
    isg.SuggestStore(None).answer("inc", s.id, "never")
    assert not (tmp_path / isg.FILE).exists()


def test_rutas_proponen_y_no_instalan(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    from app.routes import plugins as rp
    _c = _mcp_cands([_mcp("claude-directory/notion", "Notion")])
    monkeypatch.setattr(isg, "mcp_candidates", lambda: _c)
    monkeypatch.setattr(rp, "data_dir", lambda request: tmp_path)
    monkeypatch.setattr(rp, "plugins_dir", lambda request: tmp_path / "noexiste")
    with TestClient(create_app()) as c:
        r = c.post("/api/capabilities/install-suggest", json={"text": "resume mis notas de Notion", "conv": "r1"})
        assert r.status_code == 200 and r.json()["suggestion"]["kind"] == "mcp"
        assert c.post("/api/capabilities/install-suggest", json={}).status_code == 400
        assert c.post("/api/capabilities/install-suggest/answer", json={"id": "mcp:src::claude-directory/notion", "choice": "never", "conv": "r1"}).json() == {"ok": True}
        assert c.post("/api/capabilities/install-suggest/answer", json={"id": "x", "choice": "never"}).status_code == 400
        assert "mcp:src::claude-directory/notion" in c.get("/api/capabilities/install-suggest/settings").json()["never"]
        assert c.post("/api/capabilities/install-suggest/settings", json={"off": True, "forget": "*"}).json()["enabled"] is False
    from app.mcp import catalog
    assert not any("notion" in k for k in catalog._installed())                       # proponer nunca instala


# ── harness: conectores que espera un plugin ──────────────────────────────────────────────────────────────────────
def test_conector_del_plugin_que_falta_se_avisa_al_modelo(tmp_path):
    _claude_plugin(tmp_path, "ventas", "Ventas", skills=[("pipeline", "Revisa el pipeline. Úsala cuando pidan el pipeline.")], mcp=["hubspot"])

    class Sk:
        plugin = "ventas"

    class Reg:
        def get(self, sid):
            return Sk() if sid == "ventas:pipeline" else None

    falt = isg.missing_connectors(Reg(), ["ventas:pipeline"], tmp_path, tmp_path, connected=set())
    assert falt == {"ventas:pipeline": ["hubspot"]}
    assert "hubspot" in isg.connectors_hint(falt) and "No inventes" in isg.connectors_hint(falt)
    assert isg.missing_connectors(Reg(), ["ventas:pipeline"], tmp_path, tmp_path, connected={"imp-hubspot"}) == {}


# ── router de skills: por qué sí / por qué no ─────────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def reg():
    return SkillRegistry(ROOT / "config/skills")


def test_router_explica_por_que_no_activa(reg):
    assert route(reg, "hola").why_none == "few_terms"
    d = route(reg, "revisa este pull request y dime si el diff tiene problemas")
    assert d.selected and d.why_none == "" and d.near == []
    d2 = route(reg, "quiero preparar una presentación para clientes sobre ventas")
    assert not d2.selected and d2.why_none in ("weak", "no_hits", "ambiguous")
    assert near_hint(d2, reg) == "" or "use_skill" in near_hint(d2, reg)
    assert "why_none" in d2.as_dict() and "near" in d2.as_dict()


def test_casi_coincidencia_ambigua_llega_al_modelo_y_la_parcial_no(tmp_path):
    for n, desc in (("alfa-informe", "Redacta informes trimestrales de proveedores con tablas. Úsala cuando pidan informe trimestral proveedores."),
                    ("beta-informe", "Redacta informes trimestrales de proveedores con tablas. Úsala cuando pidan informe trimestral proveedores."),
                    ("gamma", "Planifica viajes y rutas en tren. Úsala cuando pidan viajes.")):
        (tmp_path / n).mkdir()
        (tmp_path / n / "SKILL.md").write_text(f"---\nname: {n}\ndescription: {desc}\n---\n1. paso\n", encoding="utf-8")
    r = SkillRegistry(tmp_path)
    d = route(r, "hazme el informe trimestral de proveedores con tablas")
    assert not d.selected and d.why_none == "ambiguous"
    assert {x["id"] for x in d.near} == {"alfa-informe", "beta-informe"}
    h = near_hint(d, r)
    assert "alfa-informe" in h and "beta-informe" in h and "use_skill" in h and "gamma" not in h
    diag = r.diagnose("hazme el informe trimestral de proveedores con tablas")
    assert {c["status"] for c in diag["candidates"][:2]} == {"ambiguous"}


def test_use_skill_con_nombre_erroneo_sugiere_las_parecidas(reg):
    from app.agent.skill_tools import _find_skills, _use_skill
    from app.agent.tools import ToolError

    class Ctx:
        extra = {"skill_registry": reg, "skill_query": "revisa este pull request y el diff"}
        workspace = None

    with pytest.raises(ToolError) as e:
        _use_skill(Ctx(), {"name": "code-reviw"})
    assert "code-review" in str(e.value) and "find_skills" in str(e.value)
    out = _find_skills(Ctx(), {"query": "revisa este pull request y el diff"})
    assert "code-review" in out and "use_skill" in out
    with pytest.raises(ToolError):
        _find_skills(Ctx(), {"query": " "})


def test_find_skills_registrada_y_de_solo_lectura():
    from app.agent.registry import build_registry
    from app.agent.skill_tools import register_skill_tools
    r = build_registry()
    register_skill_tools(r)
    t = r._tools.get("find_skills")
    assert t is not None and t.read_only


def test_plan_local_no_activa_sugerencia_por_instrucciones_genericas():
    plugin = isg.Candidate("plugin", "ejemplo", "Equipo", "Explica el plan y propone cambios solo", names=("notion",))
    query = "Lee ejemplo.py con read_file y explica por qué falla sumar. Solo plan, sin cambios."
    assert isg.detect(query, [plugin]) == []
    assert isg.detect("Abre Notion", [plugin])
