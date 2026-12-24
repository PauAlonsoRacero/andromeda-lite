"""§4.14 — pegado largo como adjunto y cola de mensajes, en Chromium real con Ollama falso."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytest.importorskip("playwright.sync_api")
if not (ROOT / "frontend/dist/index.html").exists():
    pytest.skip("falta frontend/dist (npm run build)", allow_module_level=True)
sys.path.insert(0, str(ROOT / "tests/e2e"))


def test_pegado_largo_y_cola(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/composer_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_regenerar_y_editar_ultimo_mensaje(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/actions_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_ficha_de_fiabilidad_en_el_selector(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/reliability_flow.py"), str(port), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr
    print(r.stdout)


def test_historial_fijados_y_proyectos(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/history_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_sonidos_silenciar_y_volumen(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/sound_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_temas_de_color(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/themes_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_panel_de_sistema(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/system_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_render_resoluciones_y_estilos_de_fondo(tmp_path):
    from harness import stack
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/resolution_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=240)
    assert r.returncode == 0, r.stdout + r.stderr


def test_estilo_de_respuesta(tmp_path):
    from harness import stack
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/style_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_editar_mensaje_y_ramas(tmp_path):
    from harness import stack
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/branch_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, r.stdout + r.stderr


def test_instalar_modelo_de_voz(tmp_path, monkeypatch):
    import http.server
    import json
    import threading
    files = {"config.json": b"{}", "model.bin": b"M" * 120_000, "tokenizer.json": b"{}"}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.endswith("/tree/main"):
                body = json.dumps([{"type": "file", "path": n, "size": len(b)} for n, b in files.items()]).encode()
            else:
                body = files.get(self.path.rsplit("/", 1)[-1], b"")
            self.send_response(200 if body else 404)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANDROMEDA_HF_BASE", f"http://127.0.0.1:{srv.server_port}")
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        srv.shutdown()
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    try:
        with stack(tmp_path, fake_ollama=True) as (port, ws):
            r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/voice_install_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                               capture_output=True, text=True, timeout=150)
    finally:
        srv.shutdown()
    assert r.returncode == 0, r.stdout + r.stderr


def test_cascada_del_agente(tmp_path):
    import time

    from harness import stack
    from playwright.sync_api import sync_playwright

    from app.metrics.agent_spans import AgentSpanStore
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    st = AgentSpanStore(tmp_path / "data" / "agent_spans.db")
    sp = [{"kind": "llm", "name": "m", "start_ms": 0, "ms": 800, "ok": True},
          {"kind": "tool", "name": "read_file", "start_ms": 800, "ms": 40, "ok": True},
          {"kind": "tool", "name": "run_command", "start_ms": 800, "ms": 300, "ok": False},
          {"kind": "tool", "name": "write_file", "start_ms": 1100, "ms": 0, "ok": False, "denied": True},
          {"kind": "tool", "name": "read_file", "start_ms": 1100, "ms": 12, "ok": True}]
    st.save(model="m", rounds=2, spans=sp, total_ms=1200, ts=time.time() - 120)
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/agent_waterfall_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_recorrido_de_configuracion(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/settings_tour.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=240)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("con_gpu", [True, False])
def test_hardware_en_vivo(tmp_path, monkeypatch, con_gpu):
    import os
    import stat

    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    if con_gpu:
        bindir = tmp_path / "bin"
        bindir.mkdir()
        f = bindir / "nvidia-smi"
        f.write_text("#!/bin/sh\necho '0, NVIDIA GeForce RTX 5070 Ti, 6144, 16303, 61, 148.20, 37'\n")
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        cmd = [sys.executable, str(ROOT / "tests/e2e/hardware_flow.py"), str(port), str(ws), str(tmp_path / "shots")] + ([] if con_gpu else ["sin-gpu"])
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_calidad_percibida(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/quality_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_cuadro_de_metricas(tmp_path):
    import sqlite3
    import time

    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        c = sqlite3.connect(tmp_path / "data" / "context_metrics.db")
        c.execute("""CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, model TEXT, num_ctx INTEGER,
            prompt_eval_count INTEGER, eval_count INTEGER, prompt_chars INTEGER, lang TEXT,
            total_ms REAL, load_ms REAL, prompt_eval_ms REAL, eval_ms REAL, truncated INTEGER, cached_hint INTEGER)""")
        now = time.time()
        for i in range(30):
            c.execute("INSERT INTO usage(ts,model,num_ctx,prompt_eval_count,eval_count,total_ms,load_ms,eval_ms,truncated) "
                      "VALUES(?,?,?,?,?,?,?,?,?)", (now - i * 600, "m", 4096, 800, 100, 2500 + i, 0, 2000.0, 0))
        c.commit()
        c.close()
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/metrics_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_imagen_y_dictado(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_OLLAMA_IMAGE", "1")
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/media_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_copiar_widget_como_imagen(tmp_path):
    import sqlite3
    import time
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        c = sqlite3.connect(tmp_path / "data" / "context_metrics.db")
        c.execute("""CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, model TEXT, num_ctx INTEGER,
            prompt_eval_count INTEGER, eval_count INTEGER, prompt_chars INTEGER, lang TEXT,
            total_ms REAL, load_ms REAL, prompt_eval_ms REAL, eval_ms REAL, truncated INTEGER, cached_hint INTEGER)""")
        now = time.time()
        for i in range(30):
            c.execute("INSERT INTO usage(ts,model,num_ctx,prompt_eval_count,eval_count,total_ms,load_ms,eval_ms,truncated) "
                      "VALUES(?,?,?,?,?,?,?,?,?)", (now - i * 600, "m", 4096, 800, 100, 2500 + i, 0, 2000.0, 0))
        c.commit()
        c.close()
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/copy_image_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_matriz_de_evaluacion(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/eval_matrix_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_biblioteca_en_ventana_pequena(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/library_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_interruptores_de_avisos(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/alert_switches_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_sugerencias_de_seguimiento(tmp_path):
    from harness import stack
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/suggest_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_tareas_programadas(tmp_path):
    from harness import stack
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/schedule_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_canvas_editable(tmp_path):
    from harness import stack
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/canvas_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_resumen_en_audio(tmp_path):
    from harness import stack
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/overview_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_graficos_y_cuestionarios_declarativos(tmp_path):
    from harness import stack
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/blocks_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_graficos_interactivos_y_animaciones(tmp_path):
    from harness import stack
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/viz_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_editar_solo_una_seleccion(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/selection_flow.py"), str(port), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr


def test_renombrar_el_chat_desde_la_barra(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "shots").mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/title_rename_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr
