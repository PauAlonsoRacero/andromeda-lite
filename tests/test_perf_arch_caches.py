"""PERF-ARCH (1 dic): trabajo repetido por turno del agente fuera del modelo, medido con un modelo falso instantáneo
(scripts/perf_turno_agente.py): build_registry → installed_profiles parseaba los 8 perfiles YAML de CLI en cada turno y
available_profiles releía todos los perfiles de subagente. Ahora se cachean por firma de archivo; estos tests fijan que la caché
no oculta cambios y que nadie puede modificarla desde fuera."""
import time

import yaml


def _perfil(p, binary="foo", extra=""):
    p.write_text(f"binary: {binary}\nallow: []\n{extra}", encoding="utf-8")


def test_cli_profile_se_parsea_una_vez_y_ve_los_cambios(tmp_path, monkeypatch):
    from app.mcp import cli_policy
    n = {"k": 0}
    real = yaml.safe_load

    def contar(s):
        n["k"] += 1
        return real(s)
    monkeypatch.setattr(cli_policy.yaml, "safe_load", contar)
    _perfil(tmp_path / "foo.yaml")
    for _ in range(5):
        assert cli_policy.load_profile("foo", tmp_path)["binary"] == "foo"
    assert n["k"] == 1
    time.sleep(0.01)
    _perfil(tmp_path / "foo.yaml", binary="barbaz")             # otro tamaño y otro mtime: se vuelve a leer
    assert cli_policy.load_profile("foo", tmp_path)["binary"] == "barbaz"
    assert n["k"] == 2
    (tmp_path / "foo.yaml").unlink()
    assert cli_policy.load_profile("foo", tmp_path) is None


def test_cli_profile_devuelve_copias(tmp_path):
    from app.mcp import cli_policy
    _perfil(tmp_path / "foo.yaml", extra="env_allow: [HOME]\n")
    a = cli_policy.load_profile("foo", tmp_path)
    a["env_allow"].append("SECRETO")
    a["binary"] = "otro"
    b = cli_policy.load_profile("foo", tmp_path)
    assert b["binary"] == "foo" and b["env_allow"] == ["HOME"]


_SUB = "---\nname: {n}\ndescription: d\nmodel_level: fast\ntools: []\n---\ncuerpo {n}\n"


def test_subagentes_se_cachean_y_ven_altas_bajas_y_ediciones(tmp_path, monkeypatch):
    from app.agent import subagents as sa
    n = {"k": 0}
    from app.platform_support import agent_profiles as ap
    real = ap.yaml.safe_load

    def contar(s):
        n["k"] += 1
        return real(s)
    monkeypatch.setattr(ap.yaml, "safe_load", contar)
    (tmp_path / "uno.md").write_text(_SUB.format(n="uno"), encoding="utf-8")
    assert list(sa.load(tmp_path)) == ["uno"]
    assert list(sa.load(tmp_path)) == ["uno"]
    assert n["k"] == 1
    (tmp_path / "dos.md").write_text(_SUB.format(n="dos"), encoding="utf-8")
    assert sorted(sa.load(tmp_path)) == ["dos", "uno"]
    time.sleep(0.01)
    (tmp_path / "uno.md").write_text(_SUB.format(n="uno") + "más texto\n", encoding="utf-8")
    assert "más texto" in sa.load(tmp_path)["uno"].prompt
    (tmp_path / "dos.md").unlink()
    assert list(sa.load(tmp_path)) == ["uno"]


def test_subagentes_devuelve_copias(tmp_path):
    from app.agent import subagents as sa
    (tmp_path / "uno.md").write_text(_SUB.format(n="uno"), encoding="utf-8")
    a = sa.load(tmp_path)
    a["uno"].tools.append("write_file")
    a.pop("uno")
    assert sa.load(tmp_path)["uno"].tools == []


def test_subagente_roto_sigue_fallando_sin_cachearse(tmp_path):
    import pytest

    from app.agent import subagents as sa
    (tmp_path / "malo.md").write_text("---\nname: otro\nmodel_level: fast\n---\nx\n", encoding="utf-8")
    for _ in range(2):
        with pytest.raises(sa.SubagentError):
            sa.load(tmp_path)


def test_eventlog_tiene_indice_por_ts(tmp_path):
    from app.core.db import open_db
    from app.eventlog.store import EventLog
    el = EventLog(tmp_path / "events.db")
    c = open_db(el.path)
    plan = " ".join(r[-1] for r in c.execute("EXPLAIN QUERY PLAN SELECT seq FROM events ORDER BY ts DESC LIMIT 10"))
    c.close()
    assert "idx_events_ts" in plan and "TEMP B-TREE" not in plan
