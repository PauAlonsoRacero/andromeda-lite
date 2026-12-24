"""ECO-07 — invocación de subagentes por el agente (API real + Ollama falso) y selector de estilos de plugin (Chromium real)."""
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))
DEMO = ROOT / "tests/fixtures/plugins/compat-demo"


class Api:
    def __init__(self, port):
        self.base = f"http://127.0.0.1:{port}"
        html = urllib.request.urlopen(self.base + "/", timeout=10).read().decode("utf-8", "replace")
        m = re.search(r'andromeda-token[^>]*content="([^"]+)"', html)
        self.h = {"Content-Type": "application/json", **({"X-Andromeda-Token": m.group(1)} if m else {})}

    def call(self, method, path, body=None):
        req = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(), headers=self.h, method=method)
        return json.loads(urllib.request.urlopen(req, timeout=30).read() or b"{}")

    def job(self, texto, aprobar=True, **extra):
        j = self.call("POST", "/api/agent/jobs", {"messages": [{"role": "user", "content": texto}], "model": "fake:1b", "mode": "act",
                                                  "conv_id": "c-" + str(time.time_ns()), **extra})
        events, nxt, t0 = [], 0, time.time()
        while time.time() - t0 < 60:
            p = self.call("GET", f"/api/agent/jobs/{j['job_id']}?after={nxt}")
            events += p["events"]
            nxt = p["next"]
            if p["status"] == "waiting_approval":
                for ev in [e for e in events if e.get("type") == "approval"]:
                    try:
                        self.call("POST", f"/api/agent/jobs/{j['job_id']}/approve", {"id": ev["id"], "allow": bool(aprobar), "scope": "once"})
                    except Exception:  # noqa: BLE001 — ya resuelta
                        pass
            elif p["status"] not in ("running",):
                return p["status"], events, (p.get("result") or {}).get("text", "")
            time.sleep(0.2)
        raise AssertionError("el trabajo no terminó")


def test_el_agente_invoca_un_subagente_con_aprobacion_y_estilo_de_plugin(tmp_path, monkeypatch):
    from harness import stack
    monkeypatch.setenv("ANDROMEDA_NUM_CTX", "32768")        # con 4096 (equipo de ≤ 8 GB) el presupuesto por capas recorta hasta el estilo
    monkeypatch.setenv("FAKE_OLLAMA_CTX", "32768")
    (tmp_path / "data" / "plugins").mkdir(parents=True)
    shutil.copytree(DEMO, tmp_path / "data" / "plugins" / "compat-demo")
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        (ws / "nota.txt").write_text("hola desde el archivo", encoding="utf-8")
        api = Api(port)
        # 1) aprobado por el usuario: corre el subagente, solo vuelve el resumen y el hilo lleva su traza
        estado, ev, texto = api.job("[[subagente]] revisa nota.txt")
        assert estado == "done" and "Subagente terminado" in texto
        ap = [e for e in ev if e.get("type") == "approval"]
        assert len(ap) == 1 and ap[0]["name"] == "subagent_run" and ap[0]["args"]["name"] == "explorador"
        assert [e["type"] for e in ev if e.get("type", "").startswith("subagent_")] == ["subagent_start", "subagent_done"]
        fin = next(e for e in ev if e.get("type") == "subagent_done")
        assert fin["ok"] is True and fin["tokens"] > 0
        res = next(e for e in ev if e.get("type") == "tool" and e.get("name") == "subagent_run")
        assert res["ok"] is True and "hola desde el subagente" in res["result"]
        # 2) denegado: el subagente no arranca
        estado, ev, _ = api.job("[[subagente]] revisa nota.txt", aprobar=False)
        assert not any(e.get("type") == "subagent_start" for e in ev)
        # 3) el hijo intenta escribir: no se le ofreció, no se ejecuta
        api.job("[[subagente]] [[escribe]] intenta escribir")
        assert not (ws / "intruso.txt").exists()
        # 4) estilo de plugin: sin aprobar no se aplica; aprobado, llega al prompt de sistema del agente
        _, _, t0 = api.job("[[estilo]] hola", response_style="plug-compat-demo-breve")
        assert t0 == "estilo:ninguno"
        api.call("POST", "/api/plugins/compat-demo/compat/stage")
        assert api.call("POST", "/api/plugins/compat-demo/compat/approve", {"kind": "style", "name": "plug-compat-demo-breve"})["ok"]
        _, _, t1 = api.job("[[estilo]] hola", response_style="plug-compat-demo-breve")
        assert t1 == "estilo:plugin"
        api.call("POST", "/api/plugins/compat-demo/compat/revoke", {"kind": "style", "name": "plug-compat-demo-breve"})
        assert api.job("[[estilo]] hola", response_style="plug-compat-demo-breve")[2] == "estilo:ninguno"


def test_ui_tarjeta_de_subagente_y_selector_de_estilos(tmp_path, monkeypatch):
    from harness import stack
    monkeypatch.setenv("ANDROMEDA_NUM_CTX", "32768")
    monkeypatch.setenv("FAKE_OLLAMA_CTX", "32768")
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    (tmp_path / "data" / "plugins").mkdir(parents=True)
    shutil.copytree(DEMO, tmp_path / "data" / "plugins" / "compat-demo")
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        (ws / "nota.txt").write_text("hola desde el archivo", encoding="utf-8")
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/subagent_flow.py"), str(port), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2500:]
