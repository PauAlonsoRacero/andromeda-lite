"""CORE-02 (Plan Maestro v10, G-001): `runtime` solo significa aislamiento (native | docker | wsl);
la dependencia del conector (node, uv) va en `needs`. Antes, `runtime: node|python` del catálogo llegaba a
`runtimes.wrap` y TODOS los conectores npx/uvx fallaban con «runtime desconocido»."""
import asyncio
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def _catalogo() -> dict:
    return yaml.safe_load((ROOT / "config" / "mcp_servers.yaml").read_text(encoding="utf-8"))["servers"]


def test_el_catalogo_completo_pasa_por_wrap_sin_runtime_desconocido():
    from app.mcp import runtimes
    for sid, cfg in _catalogo().items():
        argv, limpieza = runtimes.wrap(cfg, sid, list(cfg.get("command") or []), workspace=None)
        assert argv == list(cfg.get("command") or []), sid      # native: el comando no se envuelve
        assert limpieza == []


def test_el_catalogo_declara_needs_y_no_usa_runtime_para_la_dependencia():
    from app.mcp import runtime_installer as ri
    for sid, cfg in _catalogo().items():
        assert cfg.get("runtime", "native") in ("native", "docker", "wsl"), f"{sid}: runtime es aislamiento, no dependencia"
        esperado = ri.runtime_for_command(cfg.get("command") or [])
        if esperado:
            assert cfg.get("needs") == esperado, f"{sid}: needs debe ser {esperado}"


@pytest.mark.parametrize("viejo,needs", [("node", "node"), ("python", "uv"), ("uv", "uv")])
def test_compatibilidad_runtime_antiguo_se_trata_como_needs(viejo, needs):
    from app.mcp import runtimes
    cfg = {"runtime": viejo, "command": ["x"]}
    assert runtimes.isolation_of(cfg) == "native"
    assert runtimes.needs_of(cfg) == needs
    assert runtimes.wrap(cfg, "s", ["x"], workspace=None) == (["x"], [])


def test_needs_se_deduce_del_comando_si_no_se_declara():
    from app.mcp import runtimes
    assert runtimes.needs_of({"command": ["npx", "-y", "paquete@1.0.0"]}) == "node"
    assert runtimes.needs_of({"command": ["uvx", "paquete==1.0.0"]}) == "uv"
    assert runtimes.needs_of({"command": ["/usr/bin/algo"]}) is None


def test_docker_y_wsl_conservan_su_significado():
    from app.mcp import runtimes
    assert runtimes.isolation_of({"runtime": "docker"}) == "docker"
    assert runtimes.isolation_of({"runtime": "wsl"}) == "wsl"
    with pytest.raises(runtimes.RuntimeError_):
        runtimes.wrap({"runtime": "inventado"}, "s", ["x"], workspace=None)


def test_falta_node_da_un_error_accionable_y_no_lanza_nada(tmp_path, monkeypatch):
    from app.mcp import manager as m, runtime_installer as ri
    cfg = tmp_path / "mcp.yaml"
    cfg.write_text(yaml.safe_dump({"servers": {"demo": {"command": ["npx", "-y", "demo@1.0.0"], "needs": "node", "requires_key": []}}}),
                   encoding="utf-8")
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(ri, "is_available", lambda rt: False)
    lanzado = []

    async def _no(self, sid, c):
        lanzado.append(sid)
        return True

    monkeypatch.setattr(m.MCPManager, "_connect_server", _no)
    r = asyncio.run(m.MCPManager(str(cfg)).connect_one("demo"))
    assert r["connected"] is False and r["needs_runtime"] == "node"
    assert r["error_key"] == "mcp.err.needs_node" and "Node.js" in r["error"]
    assert lanzado == []


def test_la_lista_de_servidores_expone_needs(tmp_path, monkeypatch):
    from app.mcp import runtimes
    assert runtimes.public_requirement({"command": ["uvx", "p==1"], "needs": "uv"}) == {"needs": "uv", "runtime": "python", "isolation": "native"}
    assert runtimes.public_requirement({"command": ["npx", "p@1"]}) == {"needs": "node", "runtime": "node", "isolation": "native"}
