"""Fase 9.5 · generación de imágenes con proceso externo: cola de 3, cancelar la segunda, resultado de la tercera, errores claros."""
import json
import stat
import sys
import threading
import time
from pathlib import Path

import pytest

from app.media import image_gen as ig
from app.media.image_gen import ImageBackend, ImageConfig, ImageError

FAKE = Path(__file__).parent / "fixtures" / "fake_sd.py"


@pytest.fixture
def be(tmp_path):
    exe = tmp_path / "sd"
    exe.write_text(f"#!/bin/sh\nexec \"{sys.executable}\" \"{FAKE}\" \"$@\"\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    model = tmp_path / "modelo.gguf"
    model.write_bytes(b"x")
    root = tmp_path / "proj"
    root.mkdir()
    b = ImageBackend(ImageConfig(str(exe), str(model), timeout_s=20, model_license="Apache-2.0 (anotada por el usuario)"), root)
    yield b
    b.close()


def test_sin_ejecutable_o_sin_modelo_el_mensaje_es_claro(tmp_path):
    b = ImageBackend(ImageConfig(), tmp_path)
    st = b.status()
    assert not st["ready"] and len(st["problems"]) == 2
    with pytest.raises(ImageError) as e:
        b.submit("un faro")
    assert "ejecutable" in str(e.value) and "modelo" in str(e.value)


def test_genera_guarda_semilla_y_marca_ia(be):
    j = be.wait(be.submit("un faro", "512x512", seed=7).id, 20)
    assert j.status == "done" and j.out == "outputs/imagen-%s.png" % j.id
    png = (Path(j.root) / j.out).read_bytes()
    assert png.startswith(b"\x89PNG") and b"AI-generated image" in png and b"Andromeda Lite" in png
    meta = json.loads((Path(j.root) / j.out).with_suffix(".json").read_text())
    assert meta["seed"] == 7 and meta["generated_by_ai"] is True and meta["model"] == "modelo.gguf" and "Apache" in meta["model_license"]


def test_cola_de_tres_cancelar_la_segunda_y_resultado_de_la_tercera(be):
    a = be.submit("lento uno")
    b = be.submit("dos")
    c = be.submit("tres")
    time.sleep(0.5)
    assert be.get(a.id).status == "running" and be.get(b.id).status == "queued"       # la GPU es una: de uno en uno
    assert be.cancel(b.id) and be.get(b.id).status == "cancelled"
    assert be.cancel(a.id)                                                           # cancelar el que corre mata el proceso
    t0 = time.time()
    assert be.wait(c.id, 20).status == "done" and time.time() - t0 < 15              # sin esperar los 30 s del falso
    assert be.get(a.id).status == "cancelled" and be.get(b.id).status == "cancelled"
    assert not list((Path(be.get(a.id).root) / "outputs").glob(f"imagen-{a.id}*"))   # nada a medias
    assert not list((Path(c.root) / "outputs").glob(f"imagen-{b.id}*"))


def test_fallo_del_generador_se_reporta(be):
    j = be.wait(be.submit("falla ahora").id, 20)
    assert j.status == "failed" and "código 3" in j.error and "boom" in j.log_tail


def test_timeout_mata_el_proceso(be):
    be.cfg.timeout_s = 1
    j = be.wait(be.submit("lento").id, 20)
    assert j.status == "failed" and "tiempo máximo" in j.error


def test_ejecutable_inexistente_tras_configurar(be):
    be.cfg.args_template = list(ig.DEFAULT_TEMPLATE)
    be.cfg.binary = str(Path(be.cfg.binary).parent / "no-existe")
    with pytest.raises(ImageError):
        be.submit("x")


@pytest.mark.parametrize("prompt,size,seed,steps", [
    ("", None, None, None), ("x" * 2001, None, None, None), ("a\x00b", None, None, None),
    ("x", "100x100", None, None), ("x", "513x512", None, None), ("x", "99999x512", None, None), ("x", "grande", None, None),
    ("x", None, -5, None), ("x", None, 2**33, None), ("x", None, "abc", None), ("x", None, 1, 0), ("x", None, 1, 999),
])
def test_validacion_rechaza_entradas_malas(prompt, size, seed, steps):
    with pytest.raises(ImageError):
        ig.validate(prompt, size, seed, steps)


def test_el_prompt_va_como_un_solo_argumento_sin_shell(be, tmp_path):
    marca = tmp_path / "pwned"
    j = be.wait(be.submit(f"a; touch {marca}; echo `touch {marca}` $(touch {marca})").id, 20)
    assert j.status == "done" and not marca.exists()


def test_la_cola_tiene_tope(be, monkeypatch):
    soltar = threading.Event()                                    # el trabajo en curso espera aquí: en Windows el ejecutable falso no arranca y la cola se vaciaba
    monkeypatch.setattr(be, "_run", lambda j: soltar.wait(20))
    try:
        for _ in range(ig.MAX_QUEUE):
            be.submit("lento")
        with pytest.raises(ImageError) as e:
            be.submit("uno más")
        assert "cola" in str(e.value)
    finally:
        soltar.set()


def test_mark_ai_png_no_toca_lo_que_no_es_png():
    assert ig.mark_ai_png(b"no soy png", "p", 1) == b"no soy png"


def test_plantilla_invalida_vuelve_a_la_por_defecto(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"binary": "x", "model": "y", "args_template": ["--sin-prompt"]}))
    assert ImageConfig.load(p).args_template == ig.DEFAULT_TEMPLATE
    p.write_text("{roto")
    assert ImageConfig.load(p).binary == ""


def test_herramienta_y_rutas(be, tmp_path, monkeypatch):
    from app.agent.image_tools import _generate
    from app.agent.tools import ToolContext, ToolError
    from app.core.workspace import Workspace
    ctx = ToolContext(workspace=Workspace(root=be.root), extra={"image_backend": be})
    out = _generate(ctx, {"prompt": "un faro", "size": "256x256", "seed": 3})
    assert "outputs/imagen-" in out and "semilla 3" in out
    with pytest.raises(ToolError):
        _generate(ctx, {"prompt": ""})
    with pytest.raises(ToolError):
        _generate(ToolContext(workspace=Workspace(root=be.root), extra={}), {"prompt": "x"})
    from app.agent.registry import build_registry
    assert build_registry(images=True).get("generate_image") is not None and build_registry().get("generate_image") is None


def test_rutas_http_sin_configurar(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        s = c.get("/api/image-jobs/status").json()
        assert s["ready"] is False and s["problems"]
        r = c.post("/api/image-jobs/jobs", json={"prompt": "x"})
        assert r.status_code == 400 and "ejecutable" in r.json()["error"]
        assert c.get("/api/image-jobs/jobs/zzz").status_code == 404
        assert c.post("/api/image-jobs/jobs/zzz/cancel").status_code == 404
