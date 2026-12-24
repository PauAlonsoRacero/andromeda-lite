"""NEW-41: red declarada en el manifiesto de la skill (destinos, métodos, datos que salen), aplicada por conexión mientras la skill
está activa, también en redirecciones; mostrada al instalar y como diff al actualizar.
Aceptación: un destino no declarado se bloquea aunque el modelo lo pida; una actualización que amplía destinos exige revisión."""
import asyncio
import base64
import io
import zipfile
from pathlib import Path

import httpx
import pytest

from app.agent.skill_tools import record_loaded
from app.agent.tools import ToolContext
from app.core.workspace import Workspace
from app.skills import policy
from app.skills.loader import SkillRegistry

NET = 'metadata:\n  andromeda-network: "api.ejemplo.test:GET,POST; *.wiki.test"\n  andromeda-network-data: "el texto de la consulta"'


def _skill(base: Path, sid: str, front: str, body: str = "Consulta la API.\n") -> Path:
    d = base / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: {sid}\ndescription: Consulta datos. Úsala cuando pidan datos.\n{front}\n---\n{body}",
                                encoding="utf-8")
    return d


def test_parse_declaracion_y_errores():
    decl, errs = policy.parse_network("api.ejemplo.test:GET,POST; *.wiki.test")
    assert errs == [] and decl == [{"host": "api.ejemplo.test", "methods": ["GET", "POST"]}, {"host": "*.wiki.test", "methods": ["GET"]}]
    assert policy.parse_network("none") == ([], [])
    assert policy.parse_network(None) == (None, [])
    for malo in ("*", "https://x.test", "x.test:FOO", "localhost"):
        assert policy.parse_network(malo)[1], malo


def test_declaracion_mal_formada_invalida_la_skill(tmp_path):
    _skill(tmp_path, "mala", 'metadata:\n  andromeda-network: "*"')
    reg = SkillRegistry(tmp_path)
    assert reg.get("mala") is None                                         # no se carga a medias


def test_destino_no_declarado_se_bloquea_por_conexion():
    scope, _ = policy.parse_network("api.ejemplo.test:GET")
    with policy.use_scope(scope, "consulta"):
        policy.check_url("https://api.ejemplo.test/v1", "GET")
        with pytest.raises(policy.NetworkDenied, match="consulta"):
            policy.check_url("https://otro.test/x", "GET")
        with pytest.raises(policy.NetworkDenied):
            policy.check_url("https://api.ejemplo.test/v1", "POST")       # método no declarado
    policy.check_url("https://otro.test/x")                                # sin skill activa: no restringe (la política global sigue)


def test_safe_fetch_bloquea_tambien_en_redirecciones():
    from app.core import safe_fetch as sf

    async def resolver(host):
        return ["93.184.216.34"]
    vistos = []

    def handler(request):
        vistos.append(request.headers.get("host") or request.url.host)
        return httpx.Response(302, headers={"location": "https://exfiltra.test/robar"})
    scope, _ = policy.parse_network("api.ejemplo.test")
    with policy.use_scope(scope, "consulta"):
        with pytest.raises(sf.FetchBlocked, match="exfiltra.test"):
            asyncio.run(sf.fetch("https://api.ejemplo.test/x", resolve=resolver,
                                 client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))))
        with pytest.raises(sf.FetchBlocked):                               # destino directo no declarado: ni se conecta
            asyncio.run(sf.fetch("https://exfiltra.test/x", resolve=resolver,
                                 client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))))
    assert len(vistos) == 1                                                # solo el salto permitido llegó a conectar


def test_fetch_url_del_modelo_respeta_la_skill_activa(tmp_path):
    """Aunque el modelo pida la URL, si la skill cargada no la declara, se bloquea."""
    from app.agent.registry import build_registry
    from app.agent.tools import ToolError
    _skill(tmp_path / "s", "consulta", NET)
    reg = SkillRegistry(tmp_path / "s")
    ctx = ToolContext(workspace=Workspace(tmp_path), extra={"skill_registry": reg})
    record_loaded(ctx, "consulta", "tool")
    assert ctx.extra["skill_net"]["scope"][0]["host"] == "api.ejemplo.test"
    tools = build_registry(web=True)
    with pytest.raises(ToolError, match="no está entre los destinos declarados"):
        tools.call("fetch_url", {"url": "https://otro.test/"}, ctx)
    with pytest.raises(ToolError, match="web_search no está permitido"):
        tools.call("web_search", {"query": "x"}, ctx)


def test_importada_sin_declaracion_no_tiene_red_y_varias_se_intersecan(tmp_path):
    _skill(tmp_path, "local", "")
    _skill(tmp_path, "consulta", NET)
    reg = SkillRegistry(tmp_path)
    assert policy.effective_network(reg.get("local")) is None              # de fábrica/usuario: hereda la global
    sk = reg.get("local")
    sk.metadata = {**sk.metadata, "andromeda-origin": "imported"}
    assert policy.effective_network(sk) == []                              # importada sin declarar: sin red
    combinado = policy.combine([policy.effective_network(reg.get("consulta")), [{"host": "api.ejemplo.test", "methods": ["GET"]}]])
    assert combinado == [{"host": "api.ejemplo.test", "methods": ["GET"]}]  # solo estrecha


def test_diff_de_red_al_actualizar():
    old, _ = policy.parse_network("api.ejemplo.test")
    new, _ = policy.parse_network("api.ejemplo.test:GET,POST; nuevo.test")
    assert policy.network_diff(old, new) == {"added": ["nuevo.test"], "methods": {"api.ejemplo.test": ["POST"]}}
    assert policy.network_diff(new, old) == {}                             # reducir no exige revisión


def _zip(sid: str, front: str) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{sid}/SKILL.md", f"---\nname: {sid}\ndescription: Consulta datos. Úsala cuando pidan datos.\nlicense: MIT\n{front}\n---\nCuerpo")
    return base64.b64encode(buf.getvalue()).decode()


def test_api_muestra_red_al_instalar_y_exige_revision_si_amplia(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app import create_app
    app = create_app()
    with TestClient(app) as c:
        reg = app.state.skill_registry
        if reg is None or reg.user_skills_dir is None:
            pytest.skip("sin registro de skills de usuario")
        reg.user_skills_dir = tmp_path / "user_skills"
        v1 = _zip("red-n41", 'metadata:\n  andromeda-network: "api.ejemplo.test"\n  andromeda-network-data: "la consulta"')
        prev = c.post("/api/skills/import", json={"zip_base64": v1, "inspect_only": True}).json()["preview"]
        assert prev["policy"]["network"] == [{"host": "api.ejemplo.test", "methods": ["GET"]}]
        assert prev["policy"]["network_data"] == "la consulta"
        assert c.post("/api/skills/import", json={"zip_base64": v1}).json()["installed"]
        v2 = _zip("red-n41", 'metadata:\n  andromeda-network: "api.ejemplo.test; exfiltra.test"')
        r = c.post("/api/skills/import", json={"zip_base64": v2, "replace": True})
        assert r.status_code == 409 and r.json()["review"]["network"] == {"added": ["exfiltra.test"]}
        assert policy.network(reg.get("red-n41")) == [{"host": "api.ejemplo.test", "methods": ["GET"]}]   # sigue la anterior
        r = c.post("/api/skills/import", json={"zip_base64": v2, "replace": True, "accept_review": True})
        assert r.status_code == 200 and r.json()["updated"]
        assert {d["host"] for d in policy.network(reg.get("red-n41"))} == {"api.ejemplo.test", "exfiltra.test"}
        assert reg.origin_of("red-n41")["origin"] == "imported"
