"""NEW-56: perfiles de aislamiento por componente. Se prueba el argv y el entorno que se construyen y el contrato que se
declara; el aislamiento REAL de Docker, bubblewrap, Seatbelt y AppContainer no se ejecuta en esta batería."""
import json
from pathlib import Path

import pytest

from app.agent import sandbox
from app.mcp import isolation_profiles as iso
from app.mcp import runtimes

IMG = "ghcr.io/x/srv@sha256:" + "a" * 64


@pytest.fixture
def dd(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.delenv("ANDROMEDA_WORKSPACE", raising=False)
    return tmp_path


def _si(kind):
    return sandbox.SandboxInfo(kind, kind != "none", "project", True, "minimal", kind)


def test_perfiles_con_nombre_y_validacion(dd):
    assert set(iso.PROFILES) == {"solo-lectura", "sin-red", "red-limitada", "escritura-en-carpeta"}
    with pytest.raises(iso.ProfileError):
        iso.assign("mcp", "srv", "root-total")
    with pytest.raises(iso.ProfileError):
        iso.assign("mcp", "srv", "red-limitada")              # sin dominios declarados
    with pytest.raises(iso.ProfileError):
        iso.assign("mcp", "srv", "sin-red", ["api.example.com"])
    with pytest.raises(iso.ProfileError):
        iso.assign("mcp", "../../etc", "sin-red")


def test_el_perfil_persiste_y_se_aplica_tras_reiniciar(dd):
    iso.assign("mcp", "github", "sin-red")
    iso.assign("tool", "run_command", "solo-lectura")
    # «reinicio»: nada en memoria, todo se vuelve a leer del disco
    d = json.loads((dd / "datos" / "isolation_profiles.json").read_text())
    assert d["mcp"]["github"]["profile"] == "sin-red"
    assert iso.get("mcp", "github") == {"profile": "sin-red", "domains": []}
    assert iso.tool_network("run_command") is False
    iso.assign("mcp", "github", None)
    assert iso.get("mcp", "github") is None


def test_cada_componente_tiene_carpeta_propia_y_no_ve_la_de_otro(dd):
    a = iso.component_dir("mcp", "srv-a")
    b = iso.component_dir("mcp", "srv-b")
    assert a != b and a.parent == b.parent and a.is_dir()
    iso.assign("mcp", "srv-a", "sin-red")
    info = _si("seatbelt")
    plan = iso.plan_mcp("srv-a", {}, ["/usr/bin/servidor"], {"TOKEN": "x"}, sandbox_info=info)
    perfil = plan["argv"][2]
    assert plan["argv"][0] == "/usr/bin/sandbox-exec"
    assert f'(deny file-read* file-write* (subpath "{b.resolve()}"))' in perfil      # no lee la carpeta del otro
    assert f'(subpath "{a.resolve()}")' in perfil and "(deny network*)" in perfil
    assert plan["cwd"] == str(a)


def test_sin_variables_heredadas(dd, monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "no-debe-pasar")
    monkeypatch.setenv("HOME", "/Users/persona")
    iso.assign("mcp", "srv", "sin-red")
    info = _si("bwrap")
    plan = iso.plan_mcp("srv", {}, ["srv"], {"TOKEN": "declarado"}, sandbox_info=info)
    env = plan["env"]
    assert "AWS_SECRET_ACCESS_KEY" not in env and env["TOKEN"] == "declarado"
    assert env["HOME"] == plan["cwd"] and "/Users/persona" not in json.dumps(env)
    from app.mcp.protocol import build_child_env
    hijo = build_child_env({"TOKEN": "declarado"}, source=env)
    assert "AWS_SECRET_ACCESS_KEY" not in hijo


def test_bwrap_solo_lectura_monta_la_carpeta_en_ro_y_sin_red(dd):
    iso.assign("mcp", "lector", "solo-lectura")
    plan = iso.plan_mcp("lector", {}, ["srv"], {}, sandbox_info=_si("bwrap"))
    a = plan["argv"]
    raiz = str(iso.component_dir("mcp", "lector").resolve())
    pares = list(zip(a, a[1:], strict=False))
    assert ("--ro-bind", raiz) in pares and ("--bind", raiz) not in pares
    assert "--share-net" not in a and "--unshare-all" in a


def test_sin_aislamiento_real_no_arranca(dd):
    iso.assign("mcp", "srv", "sin-red")
    for kind in ("none", "unshare", "jobobject", "wsl"):
        with pytest.raises(iso.ProfileError):
            iso.plan_mcp("srv", {}, ["srv"], {}, sandbox_info=_si(kind))


def test_red_limitada_exige_contenedor_y_en_docker_usa_red_propia(dd):
    iso.assign("mcp", "web", "red-limitada", ["api.example.com"])
    with pytest.raises(iso.ProfileError, match="contenedor"):
        iso.plan_mcp("web", {}, ["srv"], {}, sandbox_info=_si("bwrap"))
    cfg = {"runtime": "docker", "image": IMG, "mounts": ["/var/run/docker.sock:/s"]}
    plan = iso.plan_mcp("web", cfg, ["srv"], {"K": "v"}, which=lambda e: "/usr/bin/docker" if e == "docker" else None)
    a = plan["argv"]
    assert "--network" in a and a[a.index("--network") + 1].endswith("-net")
    assert not any("docker.sock" in x for x in a)                                    # nunca el socket administrativo
    assert f"{iso.component_dir('mcp', 'web')}:/workspace:rw" in a                    # SOLO su carpeta propia, no la personal
    assert not any(str(Path.home()) + ":" in x for x in a)
    assert plan["effective"]["ok"] and plan["domains"] == ["api.example.com"]


def test_escritura_en_carpeta_monta_el_proyecto(dd, monkeypatch, tmp_path):
    proyecto = tmp_path / "proyecto"; proyecto.mkdir()
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(proyecto))
    iso.assign("mcp", "editor", "escritura-en-carpeta")
    plan = iso.plan_mcp("editor", {}, ["srv"], {}, sandbox_info=_si("bwrap"))
    a = plan["argv"]
    assert a[a.index(str(proyecto.resolve())) - 1] == "--bind"
    assert str(iso.component_dir("mcp", "editor").resolve()) in a                     # y su carpeta propia


def test_sin_perfil_nada_cambia(dd):
    assert iso.plan_mcp("libre", {}, ["srv"], {}) is None
    assert sandbox.wrap_argv(["x"], Path(dd), _si("none")) == ["x"]


def test_perfil_declarado_en_la_entrada_del_conector(dd):
    assert iso.get("mcp", "cat", {"isolation_profile": "sin-red"}) == {"profile": "sin-red", "domains": []}
    iso.assign("mcp", "cat", "solo-lectura")                                          # el del usuario manda
    assert iso.get("mcp", "cat", {"isolation_profile": "sin-red"})["profile"] == "solo-lectura"


def test_herramienta_nativa_con_perfil_sin_sandbox_no_se_ejecuta(dd, monkeypatch):
    iso.assign("tool", "run_command", "sin-red")
    monkeypatch.setattr(sandbox, "detect", lambda: _si("none"))
    net, why = sandbox.tool_profile_gate("run_command")
    assert net is False and why and "no confina" in why
    monkeypatch.setattr(sandbox, "detect", lambda: _si("bwrap"))
    assert sandbox.tool_profile_gate("run_command") == (False, None)
    assert sandbox.tool_profile_gate("otra") == (None, None)


def test_rutas_http_perfiles(dd):
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as c:
        d = c.get("/api/mcp/isolation").json()
        assert {p["id"] for p in d["profiles"]} == set(iso.PROFILES) and "os" in d["backend"]
        assert d["effective"]["red-limitada"]["native"]["ok"] is False
        r = c.put("/api/mcp/isolation/mcp/github", json={"profile": "sin-red"})
        assert r.status_code == 200 and r.json()["assignment"]["profile"] == "sin-red"
        assert c.put("/api/mcp/isolation/mcp/github", json={"profile": "dios"}).status_code == 422
        assert c.put("/api/mcp/isolation/nada/github", json={"profile": "sin-red"}).status_code == 422
        assert c.get("/api/mcp/isolation").json()["assignments"]["mcp"]["github"]["profile"] == "sin-red"


def _gestor_con_doble(monkeypatch, tmp_path):
    """MCPManager real con el cliente stdio sustituido por un doble que registra cómo se lanzaría el proceso."""
    from app.mcp import manager as mm
    lanzados = []

    class Doble:
        def __init__(self, server_id, command, env):
            self.server_id, self.command, self.env = server_id, command, env
            self.isolated_env = None
            self.cwd = None
            self.cleanup_argv = []
            self.last_error = "doble"

        async def connect(self):
            lanzados.append(self)
            return False                                   # no hace falta completar el handshake

        async def disconnect(self):
            pass
    monkeypatch.setattr(mm, "MCPStdioClient", Doble)
    cfg = tmp_path / "mcp_servers.yaml"
    cfg.write_text("servers: {}\n")
    return mm.MCPManager(str(cfg)), lanzados


def test_tras_reiniciar_el_gestor_aplica_el_perfil_guardado(dd, monkeypatch):
    import asyncio
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "no-debe-pasar")
    monkeypatch.setattr(sandbox, "detect", lambda: _si("bwrap"))
    iso.assign("mcp", "srv", "sin-red")
    iso._lock = __import__("threading").Lock()                          # «reinicio»: estado en memoria nuevo; solo queda el disco
    g, lanzados = _gestor_con_doble(monkeypatch, dd)
    asyncio.run(g._connect_server("srv", {"command": ["/usr/bin/servidor"], "env": {}}))
    c = lanzados[-1]
    assert c.command[0] == "bwrap" and "--unshare-all" in c.command and "--share-net" not in c.command
    assert c.cwd == str(iso.component_dir("mcp", "srv")) and "AWS_SECRET_ACCESS_KEY" not in c.isolated_env


def test_gestor_no_arranca_si_el_perfil_no_se_puede_garantizar(dd, monkeypatch):
    import asyncio
    monkeypatch.setattr(sandbox, "detect", lambda: _si("none"))
    iso.assign("mcp", "srv", "sin-red")
    g, lanzados = _gestor_con_doble(monkeypatch, dd)
    assert asyncio.run(g._connect_server("srv", {"command": ["/usr/bin/servidor"], "env": {}})) is False
    assert lanzados == [] and "Aislamiento" in g._last_errors["srv"]


def test_sin_red_no_puede_conectar_en_ningun_backend(dd):
    """La garantía «sin red» se pide al backend: bwrap sin --share-net, seatbelt con (deny network*), docker --network none."""
    iso.assign("mcp", "srv", "sin-red")
    assert "--share-net" not in iso.plan_mcp("srv", {}, ["s"], {}, sandbox_info=_si("bwrap"))["argv"]
    assert "(deny network*)" in iso.plan_mcp("srv", {}, ["s"], {}, sandbox_info=_si("seatbelt"))["argv"][2]
    a = iso.plan_mcp("srv", {"runtime": "docker", "image": IMG}, ["s"], {}, which=lambda e: "/usr/bin/docker" if e == "docker" else None)["argv"]
    assert a[a.index("--network") + 1] == "none" and "--memory" in a and "--pids-limit" in a


def test_docker_red_limitada_avisa_de_que_el_filtro_es_externo(dd):
    eff = iso.effective("red-limitada", "docker")
    assert eff["ok"] and eff["note"] and "no crea" in eff["note"]


def test_bwrap_con_perfil_pasa_las_claves_por_entorno_y_no_por_argv(dd):
    iso.assign("mcp", "srv", "sin-red")
    plan = iso.plan_mcp("srv", {}, ["s"], {"TOKEN": "secreto-x"}, sandbox_info=_si("bwrap"))
    a = plan["argv"]
    assert "secreto-x" not in " ".join(a) and plan["env"]["TOKEN"] == "secreto-x"
    assert "--clearenv" not in a                                  # el entorno ya llega sin herencia (isolated_env)
    assert a[a.index("HOME") + 1] == str(iso.component_dir("mcp", "srv"))
    # el comportamiento por defecto (run_command) no cambia: entorno limpiado por bwrap
    assert "--clearenv" in sandbox.wrap_argv(["x"], Path(dd), _si("bwrap"))


def test_herramienta_solo_lectura_monta_el_proyecto_sin_escritura(dd, monkeypatch):
    assert sandbox.tool_profile_read_only("run_command") is False                 # sin perfil, como siempre
    iso.assign("tool", "run_command", "solo-lectura")
    assert sandbox.tool_profile_read_only("run_command") is True
    a = sandbox.wrap_argv(["ls"], Path(dd), _si("bwrap"), network=False, read_only=True)
    assert ("--ro-bind", str(Path(dd).resolve())) in list(zip(a, a[1:], strict=False))


def test_segundo_plano_usa_el_perfil_de_run_command(dd, monkeypatch):
    from app.agent import background
    from app.agent.tools import ToolError
    iso.assign("tool", "run_command", "sin-red")
    monkeypatch.setattr(sandbox, "detect", lambda: _si("none"))                   # sin aislamiento real: no arranca
    with pytest.raises(ToolError, match="no confina|exige aislamiento"):
        background.start(["sleep", "1"], str(dd))
