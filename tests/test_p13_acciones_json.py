"""P13 — acciones como JSON validado (esquema, rutas hostiles por propiedades sin Hypothesis, reintento, respaldo regex)."""
import json
import random

import pytest

from app.core import actions_schema as A
from app.core import file_actions as fa


def test_esquema_prohibe_extras_y_valida():
    acts, err = A.parse(json.dumps({"acciones": [{"tool": "write_file", "path": "docs/a.md", "content": "hola"}]}))
    assert err is None and acts[0].path == "docs/a.md"
    _, err = A.parse(json.dumps({"acciones": [{"tool": "write_file", "path": "a.md", "content": "x", "sudo": True}]}))
    assert "sudo" in err and "Extra" in err or "extra" in err.lower()
    _, err = A.parse(json.dumps({"acciones": [{"tool": "format_disk", "path": "a"}]}))
    assert "tool desconocida" in err
    _, err = A.parse("no json")
    assert err.startswith("JSON no válido")
    assert A.parse(json.dumps({"acciones": [{"tool": "read_file", "path": "a"}] * 21}))[1].startswith("demasiadas")


def _hostiles():
    rnd = random.Random(13)
    base = ["..", "/etc/passwd", "C:/x", "C:\\x", "~/.ssh", "con", "PRN.txt", "aux.md", "a:b", "x.", "y ", "\\\\srv\\s", "//x",
            "a/../b", "..\\..\\z", "\x00a", "nul", "lpt1.txt", "a/./..", "COM3"]
    for _ in range(300):
        partes = [rnd.choice(base + ["ok", "docs", "a.txt"]) for _ in range(rnd.randint(1, 4))]
        sep = rnd.choice(["/", "\\", "/"])
        ruta = sep.join(partes)
        hostil = any(p in base and p != "~/.ssh" for p in partes) or ruta.startswith("~")   # «~» en medio es un nombre normal
        yield ruta, hostil


def test_propiedades_rutas_hostiles():
    for ruta, hostil in _hostiles():
        try:
            out = A._ruta(ruta)
        except ValueError:
            assert hostil, ruta
            continue
        assert not hostil, (ruta, out)
        assert "\\" not in out and ".." not in out.split("/") and not out.startswith("/")


def test_separadores_mixtos_se_normalizan():
    assert A._ruta("docs\\sub/a.md") == "docs/sub/a.md" and A._ruta("./docs//a.md") == "docs/a.md"


def test_find_actions_prefiere_json_y_no_ejecuta_a_medias():
    txt = '```andromeda:actions\n{"acciones":[{"tool":"write_file","path":"a.md","content":"x"},{"tool":"delete_file","path":"../fuera"}]}\n```'
    assert fa.find_actions(txt) == [] and "acción 1" in fa.last_json_error and ".." in fa.last_json_error
    ok = '{"acciones":[{"tool":"move_file","path":"a.md","to":"b/c.md"},{"tool":"edit_file","path":"a.md","find":"x","replace":"y"}]}'
    acts = fa.find_actions(ok)
    assert acts[0].action == "move" and acts[0].attrs == {"src": "a.md", "dst": "b/c.md"}
    assert acts[1].attrs["find"] == "x" and acts[1].attrs["replace"] == "y" and fa.last_json_error is None


def test_sin_fence_solo_con_compatibilidad(monkeypatch):
    txt = ':write path="a.md"\nhola\n'
    assert fa.find_actions(txt)
    monkeypatch.setenv("ANDROMEDA_ACTIONS_NOFENCE", "0")
    assert fa.find_actions(txt) == []
    assert fa.find_actions('```andromeda:write path="a.md"\nhola\n```')          # el fence sigue (respaldo)


def test_definiciones_nativas_y_format():
    defs = A.tool_definitions()
    assert {d["function"]["name"] for d in defs} == set(A.TOOLS)
    assert all(d["function"]["parameters"]["additionalProperties"] is False for d in defs)
    assert A.format_schema()["properties"]["acciones"]["maxItems"] == 20
    assert A.wants_file_change("crea un archivo notas.md con esto") and not A.wants_file_change("¿qué hora es?")


def test_reintento_unico_con_error_exacto():
    from app.core.actions_schema import retry_prompt
    assert "acción 0" in retry_prompt("acción 0: path: '..' no permitido") and "una vez" in retry_prompt("x").lower()


def test_reintento_en_el_ejecutor(monkeypatch):
    import asyncio

    import httpx

    from app.core import executor as ex
    llamadas = []

    class R:
        def __init__(self, c):
            self._c = c

        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": self._c}}

    class C:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, timeout=None):
            llamadas.append(json["messages"][-1]["content"])
            return R('{"acciones":[{"tool":"write_file","path":"ok.md","content":"x"}]}')
    monkeypatch.setattr(httpx, "AsyncClient", lambda **k: C())
    payload = {"messages": [{"role": "user", "content": "crea el archivo"}]}
    out = asyncio.run(ex._retry_json_actions('{"acciones":[{"tool":"write_file","path":"../x","content":""}]}', payload, "http://x", 5))
    assert "ok.md" in out and len(llamadas) == 1 and "'..' no permitido" in llamadas[0]
    assert asyncio.run(ex._retry_json_actions('{"acciones":[]}', payload, "http://x", 5)) == '{"acciones":[]}' and len(llamadas) == 1
