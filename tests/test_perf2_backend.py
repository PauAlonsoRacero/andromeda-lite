"""PERF-2 (b, 3): import perezoso de PyJWT y perfil de memoria sin releer/parsear/consolidar en cada lectura."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_importar_el_cliente_cloud_no_carga_pyjwt():
    codigo = ("import sys\nimport app.cloud.client as c\nprint('jwt' in sys.modules)\n"
              "c.verify_local_license()\nprint(c.jwt is None or c.jwt is sys.modules.get('jwt'))\n")
    out = subprocess.run([sys.executable, "-c", codigo], env={**os.environ, "PYTHONPATH": str(ROOT / "backend")},
                         capture_output=True, text=True, check=True, timeout=60)
    assert out.stdout.split() == ["False", "True"]


def test_el_atributo_jwt_sigue_admitiendo_monkeypatch(monkeypatch):
    from app.cloud import client
    monkeypatch.setattr(client, "jwt", None)
    assert client._jwt() is None and client.verify_local_license() is None


def _perfil(tmp_path):
    from app.memory.profile import MemoryProfile
    p = MemoryProfile(tmp_path / "memory_profile.json")
    p.upsert_fact("mascota:perro", "Mi perro se llama Toby")
    return p


def test_el_perfil_no_se_vuelve_a_parsear_si_no_cambio(tmp_path, monkeypatch):
    p = _perfil(tmp_path)
    p.get()
    from app.memory import profile as mod
    llamadas = []
    real = mod.json.loads
    monkeypatch.setattr(mod.json, "loads", lambda *a, **k: (llamadas.append(1), real(*a, **k))[1])
    for _ in range(5):
        assert "Toby" in p.render()
    assert llamadas == []


def test_el_perfil_ve_cambios_propios_y_externos(tmp_path):
    p = _perfil(tmp_path)
    p.get()
    p.upsert_fact("ciudad:vive", "Vivo en Badalona")                      # escritura propia
    assert "Badalona" in p.render()
    d = json.loads(p.path.read_text(encoding="utf-8"))
    d["facts"]["coche:tiene"] = "Tengo un Audi TT"
    tmp = p.path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    os.replace(tmp, p.path)                                               # escritura de otro proceso (como atomic_write)
    assert "Audi" in p.render()
    from app.memory.profile import MemoryProfile
    otro = MemoryProfile(p.path)                                          # otra instancia sobre el mismo archivo
    otro.delete_fact("coche:tiene")
    assert "Audi" not in p.render()


def test_modificar_lo_devuelto_no_toca_la_cache(tmp_path):
    p = _perfil(tmp_path)
    d = p._read()
    d["facts"].clear()
    assert "Toby" in p.render()


def test_borrar_el_archivo_vacia_el_perfil(tmp_path):
    p = _perfil(tmp_path)
    p.get()
    p.path.unlink()
    assert not p.get()["facts"]
