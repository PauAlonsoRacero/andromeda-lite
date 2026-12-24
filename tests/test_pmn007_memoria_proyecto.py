"""PMN-007 — memory.md de proyecto: lectura-modificación-escritura atómica, revisión (CAS) y sin truncado silencioso.

Caracteriza core/project_memory.py: add/edit/forget leían y escribían fuera de una misma sección crítica, `write` usaba
write_text (a medias si falla) y recortaba en silencio a MAX_CHARS (con `add` se perdía justo el dato recién añadido).
"""
import os
import threading

import pytest

from app.core import project_memory as pm

PID = "proyecto-aaa1"


@pytest.fixture(autouse=True)
def _datos(monkeypatch, tmp_path):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    yield


def test_api_compatible_write_read_roundtrip():
    assert pm.write(PID, "  - uno\n- dos  ") == "- uno\n- dos"
    assert pm.read(PID) == "- uno\n- dos\n"
    assert pm.write(PID, "") == "" and pm.read(PID) == ""
    assert pm.add(PID, "dato de prueba largo") == "dato de prueba largo"
    assert pm.add(PID, "dato de prueba largo") == "dato de prueba largo"       # idempotente
    assert pm.read(PID).count("dato de prueba largo") == 1


def test_adds_concurrentes_no_pierden_datos():
    n = 24
    barrera = threading.Barrier(n)

    def hacer(i):
        barrera.wait()
        pm.add(PID, f"dato numero {i:03d} concurrente")
    hs = [threading.Thread(target=hacer, args=(i,)) for i in range(n)]
    [h.start() for h in hs]
    [h.join() for h in hs]
    ls = pm.read(PID).splitlines()
    assert len(ls) == n, f"se perdieron {n - len(ls)} datos"


def test_add_edit_forget_concurrentes_conservan_lo_no_tocado():
    for i in range(6):
        pm.add(PID, f"base estable numero {i}")
    errs = []

    def a():
        for i in range(10):
            pm.add(PID, f"nuevo del agente {i:02d}")

    def b():
        try:
            pm.edit(PID, "base estable numero 1", "base editada numero uno")
            pm.forget(PID, "base estable numero 2")
        except Exception as exc:                # noqa: BLE001
            errs.append(exc)
    hs = [threading.Thread(target=a), threading.Thread(target=b)]
    [h.start() for h in hs]
    [h.join() for h in hs]
    t = pm.read(PID)
    assert not errs
    assert "base editada numero uno" in t and "numero 2" not in t and "numero 1\n" not in t
    assert sum(1 for i in range(10) if f"nuevo del agente {i:02d}" in t) == 10
    assert all(f"base estable numero {i}" in t for i in (0, 3, 4, 5))


def test_fallo_a_mitad_deja_la_version_anterior(monkeypatch):
    pm.write(PID, "- version anterior")

    def roto(*a, **k):
        raise OSError("disco lleno simulado")
    original = os.replace
    monkeypatch.setattr(os, "replace", roto)
    with pytest.raises(OSError):
        pm.write(PID, "- version nueva")
    monkeypatch.setattr(os, "replace", original)
    assert pm.read(PID) == "- version anterior\n"
    assert not [f for f in os.listdir(pm._file(PID).parent) if f.endswith(".tmp")]


def test_add_al_limite_avisa_y_no_recorta_en_silencio():
    base = "\n".join(f"- {'x' * 90} {i:03d}" for i in range(260))[:pm.MAX_CHARS - 40]
    pm.write(PID, base)
    antes = pm.read(PID)
    with pytest.raises(ValueError, match="llena|límite|limite"):
        pm.add(PID, "dato nuevo que ya no cabe en la memoria del proyecto " + "y" * 80)
    assert pm.read(PID) == antes                       # nada se perdió ni se recortó


def test_write_comprobado_informa_del_exceso_y_sigue_siendo_compatible():
    r = pm.write_checked(PID, "a" * (pm.MAX_CHARS + 123))
    assert r["truncated"] is True and r["excess"] == 123 and len(r["text"]) == pm.MAX_CHARS
    assert pm.write(PID, "b" * (pm.MAX_CHARS + 5)) == "b" * pm.MAX_CHARS            # API antigua: sigue recortando


def test_revision_cas_rechaza_escritura_obsoleta():
    pm.write(PID, "- uno")
    texto, rev = pm.read_versioned(PID)
    assert texto == "- uno\n" and rev == pm.revision(PID)
    pm.add(PID, "dato que cambia la revision")
    assert pm.revision(PID) != rev
    with pytest.raises(pm.ConflictError):
        pm.write_checked(PID, "- pisando lo del otro", expected_rev=rev)
    assert "dato que cambia la revision" in pm.read(PID)
    ok = pm.write_checked(PID, "- ahora si", expected_rev=pm.revision(PID))
    assert ok["text"] == "- ahora si" and ok["rev"] == pm.revision(PID)


def test_forget_no_reaparece_y_purge_borra():
    pm.add(PID, "dato temporal de prueba")
    assert pm.forget(PID, "dato temporal")
    assert "temporal" not in pm.read(PID)
    pm.add(PID, "otro dato distinto")
    assert pm.purge(PID) is True and pm.read(PID) == ""
