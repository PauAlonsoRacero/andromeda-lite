"""CODE-02: catálogo único de comandos, expansión en el agente sin tocar permisos, y cada comando documentado."""
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from app.core import slash_commands as sc

ROOT = Path(__file__).resolve().parents[1]
DOC = (ROOT / "docs/dev/code02-comandos.md").read_text(encoding="utf-8")


class _Skill:
    def __init__(self, id_, desc="Hace algo útil.", body="PASOS"):
        self.id, self.name, self.description, self.body = id_, id_, desc, body


class _Reg:
    def __init__(self, *ids, kind="skill"):
        self.skills = {i: _Skill(i) for i in ids}
        self._kind = kind

    def list_skills(self):
        return [{"id": k, "name": k, "description": v.description, "kind": self._kind} for k, v in self.skills.items()]

    def resolve(self, prompt):
        import re
        m = re.match(r"^\s*/([a-z0-9][a-z0-9-]*)(?:\s+(.*))?$", prompt or "", re.S)
        sk = self.skills.get(m.group(1)) if m else None
        return (sk, (m.group(2) or "").strip()) if sk else (None, prompt)

    def body_for(self, sk, max_tokens=5000):
        return sk.body, ""


def test_cada_comando_integrado_esta_documentado_y_tiene_descripcion():
    for c in sc.list_commands():
        assert f"`/{c['name']}`" in DOC, f"/{c['name']} no está en docs/dev/code02-comandos.md"
        assert c["description"].strip() and c["source"] == "builtin"
        for a in c["aliases"]:
            assert f"`/{a}`" in DOC, f"alias /{a} sin documentar"


@pytest.mark.parametrize("name", [c["name"] for c in sc.list_commands() if c["kind"] == "prompt"])
def test_prompt_expande_solo_con_argumentos(name):
    assert sc.expand(f"/{name}") == f"/{name}"
    assert "ARGUMENTO-X" in sc.expand(f"/{name} ARGUMENTO-X")


@pytest.mark.parametrize("name", [c["name"] for c in sc.list_commands() if c["kind"] == "action"])
def test_accion_nunca_se_expande_ni_va_al_modelo(name):
    msgs = [{"role": "user", "content": f"/{name}"}]
    out, info = sc.apply_to_messages(msgs)
    assert out == msgs and info is None


def test_catalogo_une_integrados_y_skills_sin_taparse():
    cat = sc.catalog(_Reg("pdf-resumen", "review", "plugin-x"))
    names = [c["name"] for c in cat["commands"]]
    assert "pdf-resumen" in names and "explain" in names
    assert names.count("review") == 1                                          # la skill «review» no tapa al integrado
    assert next(c for c in cat["commands"] if c["name"] == "review")["source"] == "builtin"
    assert next(c for c in cat["commands"] if c["name"] == "pdf-resumen")["source"] == "skill"
    assert cat["mcp_prompts"] == {"supported": True, "count": 0}    # MCP-PROMPTS: soportado; sin servidores no hay prompts


def test_catalogo_ignora_lo_que_no_es_skill_y_aguanta_un_registro_roto():
    # POST-MODE-01: el catálogo añade además los modos (kind="mode"); aquí se comprueba lo demás
    def sin_modos(cat):
        return [c["name"] for c in cat["commands"] if c["kind"] != "mode"]
    cat = sc.catalog(_Reg("a-b", kind="plugin"))
    assert sin_modos(cat) == [c["name"] for c in sc.list_commands()]
    assert any(c["kind"] == "mode" for c in cat["commands"])

    class Roto:
        def list_skills(self):
            raise RuntimeError("x")
    assert sin_modos(sc.catalog(Roto())) == [c["name"] for c in sc.list_commands()]


def test_agente_expande_el_ultimo_mensaje_y_no_toca_el_original_ni_los_roles():
    msgs = [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "ok"}, {"role": "user", "content": "/review def f(): pass"}]
    out, info = sc.apply_to_messages(msgs)
    assert info == {"name": "review", "source": "builtin"}
    assert "def f(): pass" in out[2]["content"] and len(out[2]["content"]) > 40
    assert msgs[2]["content"] == "/review def f(): pass"                      # original intacto
    assert out[:2] == msgs[:2] and set(out[2]) == set(msgs[2])               # mismas claves: ni herramientas ni modo
    assert sc.apply_to_messages([{"role": "user", "content": "texto normal"}])[1] is None


def test_agente_activa_skill_por_nombre():
    out, info = sc.apply_to_messages([{"role": "user", "content": "/pdf-resumen informe.pdf"}], _Reg("pdf-resumen"))
    assert info == {"name": "pdf-resumen", "source": "skill"}
    assert "[Skill activa: pdf-resumen]" in out[0]["content"] and "PASOS" in out[0]["content"] and "informe.pdf" in out[0]["content"]
    assert sc.apply_to_messages([{"role": "user", "content": "/no-existe x"}], _Reg("pdf-resumen"))[1] is None


def test_los_permisos_se_calculan_con_lo_escrito_no_con_lo_expandido():
    src = (ROOT / "backend/app/routes/agent.py").read_text(encoding="utf-8")
    assert src.index("_set_um(") < src.index("_slash(msgs")


def test_endpoint_catalogo(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        d = c.get("/api/commands/catalog", headers=h).json()
        assert {x["name"] for x in d["commands"]} >= {"explain", "clear", "help", "plan"}
        assert d["mcp_prompts"]["supported"] is True
        assert c.get("/api/commands", headers=h).json()["commands"]            # la ruta antigua sigue igual
