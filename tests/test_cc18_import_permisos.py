"""CC-18 (C4): una regla «permitir todo» importada se descarta y se muestra; nada importado concede permisos; --dry-run no escribe."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.importers import apply as iap  # noqa: E402
from app.importers import scan as isc  # noqa: E402
from tests.test_v10_eco05_importers import _arbol  # noqa: E402


def test_permitir_todo_se_descarta_y_se_muestra(tmp_path):
    base = _arbol(tmp_path / "o")
    (base / ".claude" / "settings.json").write_text(json.dumps({
        "permissions": {"allow": ["Bash(*)", "Read"], "defaultMode": "bypassPermissions"},
        "hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "echo"}]}]}}), encoding="utf-8")
    (base / ".codex").mkdir()
    (base / ".codex" / "config.toml").write_text('approval_policy = "never"\nsandbox_mode = "danger-full-access"\n', encoding="utf-8")
    rep = isc.preview(base)
    perm = {i["name"]: i for i in rep["items"] if i["kind"] == "permission"}
    assert perm["claude:settings.json"]["status"] == "omitted" and perm["claude:settings.json"]["severity"] == "alta"
    assert "GRAVE" in perm["claude:settings.json"]["reason"]
    assert perm["codex:config.toml"]["severity"] == "alta"
    assert rep["counts"]["omitted"] >= 2
    # los hooks siguen visibles y apagados
    assert any(i["kind"] == "hook" and i["status"] == "disabled" for i in rep["items"])


def test_no_se_escribe_nada_con_permisos_ni_se_activa(tmp_path, monkeypatch):
    data = tmp_path / "d"
    data.mkdir()
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(data))
    base = _arbol(tmp_path / "o")
    (base / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["*"]}}), encoding="utf-8")
    antes = sorted(p.name for p in data.rglob("*"))
    isc.preview(base)
    assert sorted(p.name for p in data.rglob("*")) == antes          # previsualizar = dry-run: no escribe
    res = iap.apply(base, data)
    blob = json.dumps(list(data.rglob("*.json")) and [p.read_text() for p in data.rglob("*.json")])
    assert "bypassPermissions" not in blob and '"allow"' not in blob.replace('"allow":""', "")
    assert res["activated"] is False
    assert any(i["kind"] == "permission" and i["status"] == "omitted" for i in res["report"]["items"])
    assert all(i["status"] != "safe" for i in res["report"]["items"] if i["kind"] in ("mcp", "hook", "permission"))


def test_permisos_inocuos_tambien_se_muestran_sin_gravedad(tmp_path):
    base = _arbol(tmp_path / "o")
    (base / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["Read(src/**)"]}}), encoding="utf-8")
    p = [i for i in isc.preview(base)["items"] if i["kind"] == "permission"]
    assert p and p[0]["severity"] == "media" and p[0]["status"] == "omitted"
