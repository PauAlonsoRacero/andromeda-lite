"""P8 + P66: formato de paquete, catálogo, instalar/autorizar/activar/actualizar separados, colisiones, rollback y Claude parcial."""
import json

import pytest

from app import packages as pk


def paquete(tmp_path, name="notas", version="1.0.0", perms=None, skills=("resumir",), hooks=None, carpeta=None, author=None):
    d = tmp_path / (carpeta or f"{name}-{version}")
    d.mkdir(parents=True)
    m = {"name": name, "version": version, "description": "Paquete de prueba", "permissions": perms or {"sandbox": "workspace", "network": "off"},
         **({"author": author} if author else {}),
         "components": {"skills": list(skills), **({"hooks": hooks} if hooks else {})}}
    (d / pk.MANIFEST).write_text(json.dumps(m), encoding="utf-8")
    for s in skills:
        (d / "skills" / s).mkdir(parents=True)
        (d / "skills" / s / "SKILL.md").write_text(f"---\nname: {s}\ndescription: Resume textos. Úsala cuando pidan un resumen.\n---\n1. Lee.\n",
                                                   encoding="utf-8")
    return d


def test_valido(tmp_path):
    r = pk.validate_package(paquete(tmp_path))
    assert r["ok"], r["errors"]


@pytest.mark.parametrize("cambio,frase", [({"name": "Mal_Nombre"}, "name"), ({"version": "1.0"}, "semver"),
                                          ({"permissions": {"tools": ["*"]}}, "excesivos"),
                                          ({"permissions": {"network": "allowlist"}}, "dominios"),
                                          ({"permissions": {"sandbox": "root"}}, "sandbox")])
def test_invalidos(tmp_path, cambio, frase):
    d = paquete(tmp_path)
    m = json.loads((d / pk.MANIFEST).read_text())
    m.update(cambio)
    (d / pk.MANIFEST).write_text(json.dumps(m))
    r = pk.validate_package(d)
    assert not r["ok"] and any(frase in e for e in r["errors"]), r["errors"]


def test_hooks_de_tipo_no_permitido(tmp_path):
    r = pk.validate_package(paquete(tmp_path, hooks=[{"event": "pre_tool", "type": "http", "url": "https://x"}]))
    assert not r["ok"] and any("hook no permitido" in e for e in r["errors"])


def test_hash_incorrecto(tmp_path):
    s = pk.PackageStore(tmp_path / "datos")
    with pytest.raises(pk.PackageError, match="sha256"):
        s.install(paquete(tmp_path), expected_sha256="0" * 64)


def test_digest_determinista_y_sensible(tmp_path):
    d = paquete(tmp_path)
    a = pk.digest(d)
    assert a == pk.digest(d)
    (d / "skills" / "resumir" / "SKILL.md").write_text("cambio", encoding="utf-8")
    assert pk.digest(d) != a


def test_ciclo_instalar_autorizar_activar_separados(tmp_path):
    s = pk.PackageStore(tmp_path / "datos")
    d = paquete(tmp_path)
    r = s.install(d, expected_sha256=pk.digest(d))
    assert r["status"] == "installed" and s.active_for() == []
    with pytest.raises(pk.PackageError, match="autoriza"):
        s.activate("notas")
    s.authorize("notas", digest_seen=pk.digest(d))
    s.activate("notas", project_id="proj-a")
    assert s.active_for("proj-a") == ["notas"] and s.active_for("proj-b") == [] and s.active_for() == []


def test_actualizacion_que_amplia_permisos_queda_pendiente_y_rollback(tmp_path):
    s = pk.PackageStore(tmp_path / "datos")
    v1 = paquete(tmp_path)
    s.install(v1)
    s.authorize("notas", digest_seen=pk.digest(v1))
    s.activate("notas")
    v2 = paquete(tmp_path, version="1.1.0", perms={"sandbox": "workspace", "network": "allowlist", "domains": ["api.example.org"]})
    r = s.install(v2)
    assert r["status"] == "pending_review" and r["diff"]["network"] == ["off", "allowlist"] and r["diff"]["domains"] == ["api.example.org"]
    assert s.get("notas")["version"] == "1.0.0" and s.active_for() == ["notas"]          # la anterior sigue activa
    s.review("notas", accept=True)
    assert s.get("notas")["version"] == "1.1.0" and s.get("notas")["authorized"] is None
    with pytest.raises(pk.PackageError):
        s.activate("notas")                                                             # permisos nuevos sin autorizar
    s.rollback("notas")
    assert s.get("notas")["version"] == "1.0.0" and s.get("notas")["authorized"]


def test_colisiones_explicitas(tmp_path):
    s = pk.PackageStore(tmp_path / "datos")
    for n in ("uno", "dos"):
        d = paquete(tmp_path, name=n, skills=("resumir",))
        s.install(d)
        s.authorize(n, digest_seen=pk.digest(d))
        s.activate(n)
    c = s.components()
    assert sorted(c["components"]) == ["dos:resumir", "uno:resumir"] and c["collisions"] == {"resumir": ["dos", "uno"]}


def test_plugin_de_claude_parcial(tmp_path):
    d = tmp_path / "cp"
    (d / ".claude-plugin").mkdir(parents=True)
    (d / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "cp", "version": "0.1.0", "description": "x", "hooks": {}}))
    (d / "agents").mkdir()
    r = pk.validate_package(d)
    assert r["format"] == "claude" and any("hooks" in u for u in r["unsupported"]) and any("agents" in u for u in r["unsupported"])


def test_symlink_rechazado(tmp_path):
    import os
    d = paquete(tmp_path)
    if os.name == "nt":
        pytest.skip("symlinks POSIX")
    os.symlink("/etc/passwd", d / "skills" / "enlace")
    assert not pk.validate_package(d)["ok"]


def test_catalogo():
    ok = {"packages": [{"name": "notas", "source": {"type": "git", "ref": "v1.0.0"}, "sha256": "a" * 64, "risk": "normal", "summary": "s"}]}
    assert pk.validate_catalog(ok) == []
    malo = {"packages": [{"name": "x", "source": {"type": "ftp"}, "sha256": "corto", "risk": "medio"}]}
    errs = pk.validate_catalog(malo)
    assert any("sha256" in e for e in errs) and any("source.type" in e for e in errs) and any("summary" in e for e in errs)


def test_cli_validate(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    cli = Path(__file__).resolve().parents[1] / "cli" / "andromeda_cli.py"
    r = subprocess.run([sys.executable, str(cli), "plugin", "validate", str(paquete(tmp_path))], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "OK" in r.stdout


def test_skills_de_paquete_activo_y_autorizado_se_cargan(tmp_path):
    from app import plugins as pl
    from app.skills.loader import SkillRegistry
    datos = tmp_path / "datos"
    s = pk.PackageStore(datos)
    d = paquete(tmp_path, name="extra", skills=("resumen-paquete",))
    s.install(d)
    vacio = tmp_path / "plugins"
    vacio.mkdir()
    assert not any(e[1] == "extra" for e in pl.enabled_skill_dirs(vacio, datos))      # instalado ≠ activo
    s.authorize("extra", digest_seen=pk.digest(d))
    s.activate("extra")
    dirs = pl.enabled_skill_dirs(vacio, datos)
    assert any(e[1] == "extra" for e in dirs)
    reg = SkillRegistry(tmp_path / "sin-skills")
    reg.set_extra_dirs(dirs)
    assert any("resumen-paquete" in i for i in reg.skills)
