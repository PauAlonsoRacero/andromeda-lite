"""SEC-03 (Plan Maestro v10, G-002/G-003): una sola resolución de claves y ningún secreto en la línea de comandos."""
import asyncio
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CANARIO = "CANARIO-sec03-7f3a9c"


class _ClienteFalso:
    visto: dict = {}

    def __init__(self, server_id, command, env):
        type(self).visto = {"command": list(command), "env": dict(env)}
        self.tools, self.last_error, self.cleanup_argv = [], "", []

    async def connect(self):
        return True


def _manager(tmp_path, monkeypatch, servidor: dict, claves: dict):
    from app.mcp import manager as m, secrets_store, runtime_installer as ri
    cfg = tmp_path / "mcp.yaml"
    cfg.write_text(yaml.safe_dump({"servers": {"demo": servidor}}), encoding="utf-8")
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    for k in claves:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(secrets_store, "get", lambda k: claves.get(k))
    monkeypatch.setattr(ri, "is_available", lambda rt: True)
    monkeypatch.setattr(m, "MCPStdioClient", _ClienteFalso)
    return m.MCPManager(str(cfg))


def test_clave_solo_en_el_almacen_basta_para_conectar(tmp_path, monkeypatch):
    mg = _manager(tmp_path, monkeypatch, {"command": ["npx", "-y", "demo@1.0.0"], "needs": "node", "requires_key": ["DEMO_KEY"],
                                          "env": {"DEMO_KEY": "${DEMO_KEY}"}}, {"DEMO_KEY": CANARIO})
    r = asyncio.run(mg.connect_one("demo"))
    assert r.get("needs_key") is None and r["connected"] is True
    assert _ClienteFalso.visto["env"]["DEMO_KEY"] == CANARIO


def test_el_secreto_no_llega_a_argv_y_viaja_por_el_entorno(tmp_path, monkeypatch):
    mg = _manager(tmp_path, monkeypatch, {
        "command": ["npx", "-y", "mcp-remote@0.15.1", "https://ejemplo.invalid/mcp", "--header", "Authorization:Bearer ${DEMO_TOKEN}"],
        "needs": "node", "requires_key": ["DEMO_TOKEN"], "env": {"DEMO_TOKEN": "${DEMO_TOKEN}"}}, {"DEMO_TOKEN": CANARIO})
    assert asyncio.run(mg.connect_one("demo"))["connected"] is True
    visto = _ClienteFalso.visto
    assert not any(CANARIO in parte for parte in visto["command"]), "el secreto no puede aparecer en argv (visible con ps)"
    assert "Authorization:Bearer ${DEMO_TOKEN}" in visto["command"]          # lo expande el proceso hijo desde SU entorno
    assert visto["env"]["DEMO_TOKEN"] == CANARIO


def test_las_variables_que_no_son_secretos_si_se_expanden_en_el_comando(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", "/tmp/proyecto-x")
    mg = _manager(tmp_path, monkeypatch, {"command": ["uvx", "demo==1.0.0", "--repository", "${ANDROMEDA_WORKSPACE}"], "needs": "uv",
                                          "requires_key": []}, {})
    asyncio.run(mg.connect_one("demo"))
    assert _ClienteFalso.visto["command"][-1] == "/tmp/proyecto-x"


def test_una_variable_opcional_sin_valor_no_se_pasa_vacia(tmp_path, monkeypatch):
    monkeypatch.delenv("DEMO_HOST", raising=False)
    mg = _manager(tmp_path, monkeypatch, {"command": ["uvx", "demo==1.0.0"], "needs": "uv", "requires_key": ["DEMO_KEY"],
                                          "env": {"DEMO_KEY": "${DEMO_KEY}", "DEMO_HOST": "${DEMO_HOST}"}}, {"DEMO_KEY": CANARIO})
    asyncio.run(mg.connect_one("demo"))
    assert "DEMO_HOST" not in _ClienteFalso.visto["env"]        # vacía pisaría el valor por defecto del conector


def test_ningun_conector_del_catalogo_expande_un_secreto_fuera_de_una_cabecera_de_mcp_remote():
    servers = yaml.safe_load((ROOT / "config" / "mcp_servers.yaml").read_text(encoding="utf-8"))["servers"]
    for sid, cfg in servers.items():
        cmd = [str(c) for c in cfg.get("command") or []]
        for clave in cfg.get("requires_key") or []:
            for i, parte in enumerate(cmd):
                if "${" + clave + "}" in parte or "$" + clave in parte:
                    assert any("mcp-remote" in c for c in cmd) and cmd[i - 1] == "--header", f"{sid}: {clave} en argv"
                    assert clave in (cfg.get("env") or {}), f"{sid}: {clave} debe ir también en env"


def test_resolve_secret_es_la_unica_puerta():
    from app.mcp import secrets_store
    assert callable(secrets_store.resolve_secret)
    fuente = (ROOT / "backend" / "app" / "mcp" / "manager.py").read_text(encoding="utf-8")
    assert "_os.environ.get(k)" not in fuente


def test_la_lista_de_conectores_dice_de_donde_sale_la_clave(tmp_path, monkeypatch):
    from app.mcp import secrets_store
    secrets_store.init(tmp_path)
    secrets_store.set_key("SEC03_K", "guardada")
    monkeypatch.setenv("SEC03_E", "del-entorno")
    assert secrets_store.source_of("SEC03_K") == "store"
    assert secrets_store.source_of("SEC03_E") == "env"
    assert secrets_store.source_of("SEC03_NADA") is None
    secrets_store.delete_key("SEC03_K")


def test_el_canario_no_sale_en_stderr_errores_ni_informe(tmp_path, monkeypatch):
    """SEC-03 paso 3: un secreto resuelto se enmascara aunque no tenga forma de token conocida."""
    from app.core import support_report
    from app.mcp import secrets_store
    canario = CANARIO + "-zz91"
    mg = _manager(tmp_path, monkeypatch, {"command": ["uvx", "demo==1.0.0"], "needs": "uv", "requires_key": ["DEMO_KEY"],
                                          "env": {"DEMO_KEY": "${DEMO_KEY}"}}, {"DEMO_KEY": canario})
    monkeypatch.setattr(secrets_store, "get", lambda k: canario if k == "DEMO_KEY" else None)
    asyncio.run(mg.connect_one("demo"))
    mg._last_errors["demo"] = f"auth failed with key {canario}"

    class _C:
        def stderr_text(self):
            return f"401 for token {canario}\n"
    mg._clients["demo"] = _C()
    assert canario not in mg.stderr_tail("demo") and "[REDACTADO]" in mg.stderr_tail("demo")
    assert canario not in mg.last_error("demo")
    assert canario not in support_report.sanitize(f"informe: {canario}")


def test_obsidian_categoria_clave_y_host():
    """CORE-02 paso 6 / SEC-03: Obsidian pide su API key; el host es opcional (mcp-obsidian usa 127.0.0.1 por defecto)
    y, sin valor, no se pasa vacío (lo cubre test_una_variable_opcional_sin_valor_no_se_pasa_vacia)."""
    ob = yaml.safe_load((ROOT / "config" / "mcp_servers.yaml").read_text(encoding="utf-8"))["servers"]["obsidian"]
    assert ob["category"] == "Notas" and ob["needs"] == "uv"
    assert ob["requires_key"] == ["OBSIDIAN_API_KEY"]
    assert ob["env"]["OBSIDIAN_HOST"] == "${OBSIDIAN_HOST}"
