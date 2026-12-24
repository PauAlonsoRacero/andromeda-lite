"""CC-33 · deny de nombre desnudo retira la herramienta del contexto; reglas por parámetro; un deny no se salta por especificidad
ni por otra forma de escribir la ruta; las reglas de comando no son frontera (y se avisa)."""
import pytest

from app.agent import permissions as P
from app.agent.permissions import PermissionEngine, parse_rule, rule_warning
from app.agent.tools import Tool, default_registry
from app.core import policy_decl
from app.core.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    (root / "docs").mkdir(parents=True)
    return Workspace(root=root.resolve())


def eng(ws, *rules, mode="ask"):
    reg = default_registry()
    reg.register(Tool("fetch_url", "descarga", {"type": "object", "properties": {}}, lambda c, a: "x", read_only=True, external=True))
    e = PermissionEngine(reg, ws, mode=mode, rules=[parse_rule(r) for r in rules])
    e._decl = policy_decl.DeclPolicy.from_dict({})          # sin policy.yaml de la máquina
    return e


def test_block_desnudo_retira_la_herramienta_del_contexto(ws):
    e = eng(ws, "block:delete")
    e.install_hiding()
    nombres = [s["function"]["name"] if "function" in s else s.get("name") for s in e.registry.schemas("act")]
    assert "delete" not in nombres and "write_file" in nombres
    assert "delete" not in e.registry.names("act")
    assert e.decide("delete", {"path": "a.txt"}).action == "deny"      # y si lo pide igualmente, se deniega
    assert "delete" in e.hidden_tools() and "delete" not in e.visible_tools()


def test_block_con_patron_no_oculta_la_herramienta(ws):
    e = eng(ws, "block:write_file(secrets/**)")
    e.install_hiding()
    assert "write_file" in e.registry.names("act")
    assert e.decide("write_file", {"path": "secrets/k.txt", "content": "x"}).action == "deny"


def test_block_con_asterisco_equivale_a_nombre_desnudo(ws):
    e = eng(ws, "block:delete(*)")
    e.install_hiding()
    assert "delete" not in e.registry.names("act")


def test_policy_yaml_deny_tambien_oculta(ws):
    e = eng(ws)
    e._decl = policy_decl.DeclPolicy.from_dict({"tools": {"delete": "deny"}})
    e.install_hiding()
    assert "delete" not in e.registry.names("act") and "write_file" in e.registry.names("act")


def test_herramienta_mcp_registrada_despues_queda_oculta(ws):
    e = eng(ws, "block:mcp__srv__borrar")
    e.install_hiding()
    e.registry.register(Tool("mcp__srv__borrar", "borra", {"type": "object", "properties": {}}, lambda a, c: "x"))
    assert "mcp__srv__borrar" not in e.registry.names("act")


def test_regla_por_parametro_bloquea_la_llamada_que_lo_usa(ws):
    e = eng(ws, "block:write_file(@content=*PASSWORD*)")
    d = e.decide("write_file", {"path": "n.txt", "content": "mi PASSWORD es"})
    assert d.action == "deny" and d.reason.startswith("regla block")
    assert e.decide("write_file", {"path": "n.txt", "content": "hola"}).action != "deny"
    e2 = eng(ws, "block:fetch_url(@url=*evil.example*)")
    d = e2.decide("fetch_url", {"url": "https://x.EVIL.example/a"})
    assert d.action == "deny" and d.reason.startswith("regla block")                      # sin distinguir mayúsculas
    assert e2.decide("fetch_url", {"url": "https://ok.example/a"}).action != "deny"
    assert e2.registry.get("fetch_url") is not None


def test_patron_de_ruta_en_block_mira_tambien_url(ws):
    e = eng(ws, "block:fetch_url(*evil.example*)")
    d = e.decide("fetch_url", {"url": "https://evil.example/x"})
    assert d.action == "deny" and d.reason.startswith("regla block")


def test_param_de_lista_y_parametro_ausente(ws):
    e = eng(ws, "block:write_file(@tags=peligro)")
    assert e.decide("write_file", {"path": "a", "content": "", "tags": ["x", "peligro"]}).action == "deny"
    assert e.decide("write_file", {"path": "a", "content": ""}).action != "deny"      # sin el parámetro, la regla no aplica


def test_allow_no_salta_un_deny_por_especificidad(ws):
    e = eng(ws, "block:write_file(docs/*)", "allow:write_file(docs/a.md)", "allow:write_file", mode="accept_edits")
    assert e.decide("write_file", {"path": "docs/a.md", "content": "x"}).action == "deny"
    e = eng(ws, "allow:write_file(docs/a.md)", "block:write_file", mode="accept_edits")
    assert e.decide("write_file", {"path": "docs/a.md", "content": "x"}).action == "deny"


@pytest.mark.parametrize("ruta", ["docs/../docs/a.md", "./docs/a.md", "DOCS/A.MD", "docs//a.md"])
def test_un_deny_no_se_esquiva_cambiando_la_ruta(ws, ruta):
    e = eng(ws, "block:write_file(docs/a.md)")
    assert e.decide("write_file", {"path": ruta, "content": "x"}).action == "deny"


def test_deny_por_ruta_absoluta_dentro_del_proyecto(ws):
    e = eng(ws, "block:write_file(docs/a.md)")
    assert e.decide("write_file", {"path": str(ws.root / "docs" / "a.md"), "content": "x"}).action == "deny"


def test_allow_no_se_amplia_con_dotdot(ws):
    e = eng(ws, "allow:write_file(docs/**)")
    assert e.decide("write_file", {"path": "docs/../otro.md", "content": "x"}).reason != "regla allow:write_file"
    assert e.decide("write_file", {"path": "docs/n.md", "content": "x"}).action == "allow"


def test_reglas_de_comando_no_son_frontera_y_se_avisa(ws):
    r = parse_rule("block:run_command(@command=curl *)")
    assert r.matches("run_command", {"command": "curl http://x"})
    assert not r.matches("run_command", {"command": "/usr/bin/curl http://x"})     # límite real: documentado y avisado
    assert not r.matches("run_command", {"command": "sh -c 'curl http://x'"})
    w = rule_warning(r)
    assert w and "NO es una frontera" in w and "sh -c" in w
    assert rule_warning(parse_rule("block:write_file(docs/*)")) is None
    assert rule_warning(parse_rule("block:run_command")) is None                  # nombre desnudo: sí es frontera (retira la herramienta)
