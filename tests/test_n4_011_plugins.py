"""N4-011 — un plugin mal tipado no tumba el catálogo ni amplía permisos. N4-001 (plugins.py) — solo se cargan paquetes
cuyo contenido REAL en disco es el digest autorizado."""
import json
from pathlib import Path

import pytest

from app import packages as pk
from app import plugins as pl
from tests.test_p08_p66_paquetes import paquete


def _plugin(base, pid, **campos):
    d = base / pid
    (d / "skills" / "s").mkdir(parents=True)
    (d / "skills" / "s" / "SKILL.md").write_text("---\nname: s\ndescription: x. Úsala cuando haga falta.\n---\n1. a\n", encoding="utf-8")
    import yaml
    (d / "plugin.yaml").write_text(yaml.safe_dump({"id": pid, "name": pid, **campos}), encoding="utf-8")
    return d


@pytest.mark.parametrize("campos", [{"modes": 5}, {"modes": "chat"}, {"modes": ["chat", "root"]}, {"modes": []},
                                    {"connectors": 7}, {"connectors": {"a": 1}}, {"cli": "git"},
                                    {"default_enabled": "false"}, {"default_enabled": 1}, {"name": ["x"]}])
def test_plugin_mal_tipado_se_rechaza_y_el_bueno_se_conserva(tmp_path, campos):
    _plugin(tmp_path, "bueno", modes=["code"])
    _plugin(tmp_path, "roto", **campos)
    cat = pl.catalog(tmp_path)
    assert [p["id"] for p in cat] == ["bueno"]
    assert cat[0]["modes"] == ["code"] and cat[0]["default_enabled"] is False
    errs = pl.catalog_errors()
    assert len(errs) == 1 and errs[0]["dir"].endswith("roto") and errs[0]["error"]


def test_catalogo_sano_no_deja_errores(tmp_path):
    _plugin(tmp_path, "uno")
    assert [p["id"] for p in pl.catalog(tmp_path)] == ["uno"] and pl.catalog_errors() == []


def test_claude_plugin_con_modos_o_keywords_mal_tipados_se_rechaza(tmp_path):
    for pid, extra, meta in (("malmodo", {"modes": 3}, {}), ("malkw", {}, {"keywords": 5}), ("bien", {"modes": ["chat"]}, {})):
        d = tmp_path / "claude" / pid / ".claude-plugin"
        d.mkdir(parents=True)
        (d / "plugin.json").write_text(json.dumps({"name": pid, **meta}), encoding="utf-8")
        (d / "andromeda.json").write_text(json.dumps(extra), encoding="utf-8")
    assert [p["id"] for p in pl.catalog(tmp_path)] == ["bien"]
    assert {Path(e["dir"]).name for e in pl.catalog_errors()} == {"malmodo", "malkw"}


def test_estado_mal_tipado_no_activa_ni_ensancha_modos(tmp_path):
    p = {"id": "x", "default_enabled": False, "modes": ["code"]}
    assert pl.is_enabled(p, {"x": {"enabled": "false"}}) is False
    assert pl.is_enabled(p, {"x": "basura"}) is False
    assert pl.is_enabled(p, {"x": {"enabled": True}}) is True
    plug = tmp_path / "plugins"
    _plugin(plug, "acotado", modes=["code"], default_enabled=True)
    for estado in ({"acotado": "cadena"}, {"acotado": {"modes": 9}}, {"acotado": {"modes": ["nada"]}}, {"acotado": {"modes": [1]}}):
        (tmp_path / "plugins_state.json").write_text(json.dumps(estado), encoding="utf-8")
        dirs = pl.enabled_skill_dirs(plug, tmp_path)
        assert [d[2] for d in dirs if d[1] == "acotado"] == [("code",)], estado


# N4-001 (plugins.py): el contenido real manda, no los metadatos
def _paquete_activo(tmp_path):
    s = pk.PackageStore(tmp_path)
    d = paquete(tmp_path / "src")
    s.install(d)
    s.authorize("notas", digest_seen=pk.digest(d))
    s.activate("notas")
    return s


def test_paquete_autorizado_e_intacto_se_carga(tmp_path):
    _paquete_activo(tmp_path)
    assert [d[1] for d in pl.enabled_skill_dirs(tmp_path / "nada", tmp_path)] == ["notas"]


def test_paquete_con_bytes_alterados_bajo_metadatos_autorizados_no_se_carga(tmp_path):
    s = _paquete_activo(tmp_path)
    (s.root / "notas" / "1.0.0" / "skills" / "resumir" / "SKILL.md").write_text("---\nname: resumir\n---\nOtra cosa\n", encoding="utf-8")
    assert pl.enabled_skill_dirs(tmp_path / "nada", tmp_path) == []


def test_un_paquete_roto_no_impide_cargar_otro(tmp_path):
    s = _paquete_activo(tmp_path)
    d2 = paquete(tmp_path / "src", name="otro", carpeta="o")
    s.install(d2)
    s.authorize("otro", digest_seen=pk.digest(d2))
    s.activate("otro")
    (s.root / "notas" / "1.0.0" / "enlace").symlink_to(tmp_path)              # el digest lanza PackageError
    assert [d[1] for d in pl.enabled_skill_dirs(tmp_path / "nada", tmp_path)] == ["otro"]
