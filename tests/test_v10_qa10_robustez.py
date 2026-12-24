"""QA-10 · robustez, migración y recuperación. Cada escenario tiene un resultado esperado (docs/dev/qa10-robustez.md):

  R1 Ollama cae y vuelve · R2 backend reiniciado · R3 archivo de estado corrupto · R4 disco casi lleno
  R5 actualización desde 1.1 sin pérdida · R6 restauración de copia · R7 anonimizador de datos reales.
Todo en carpetas temporales: nunca se tocan datos reales."""
import errno
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import create_app

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import qa08_rendimiento as q8  # noqa: E402  (reutiliza el Ollama falso con tokens)

TOK = {"X-Andromeda-Token": "qa10"}


def _app(tmp_path, monkeypatch, name="d"):
    d = tmp_path / name
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(d))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / (name + "ws")))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    return TestClient(create_app()), d


def _conv(i, n=3):
    return {"id": f"c{i}", "title": f"Chat {i}", "createdAt": 1700000000 + i,
            "messages": [{"role": "user" if k % 2 == 0 else "assistant", "content": f"mensaje {k} de {i}"} for k in range(n)]}


# ── R1 + R2: procesos reales (uvicorn) con un Ollama falso que se apaga y vuelve ─────────────────────────────────────────
class _Stack:
    def __init__(self, tmp: Path):
        self.tmp, self.data, self.port_ollama, self.port = tmp, tmp / "data", q8._puerto(), q8._puerto()
        (tmp / "ws").mkdir(exist_ok=True)
        self.data.mkdir(exist_ok=True)
        self.srv = self.proc = None

    def ollama_on(self):
        conexiones = self.conexiones = []

        class Falso(q8._Falso):                                  # recuerda las conexiones para cortarlas al «caer» (como un proceso que muere)
            def setup(self):
                super().setup()
                conexiones.append(self.connection)
        self.srv = ThreadingHTTPServer(("127.0.0.1", self.port_ollama), Falso)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def ollama_off(self):
        self.srv.shutdown()
        self.srv.server_close()
        for cx in self.conexiones:
            try:
                cx.shutdown(2)
            except OSError:
                pass
        self.srv = None

    def backend_on(self):
        env = {**os.environ, "ANDROMEDA_ENVIRONMENT": "test", "ANDROMEDA_RATE_LIMIT": "0", "ANDROMEDA_DATA_DIR": str(self.data),
               "ANDROMEDA_WORKSPACE": str(self.tmp / "ws"), "ANDROMEDA_SECRETS_BACKEND": "file", "ANDROMEDA_PORT": str(self.port),
               "HOME": str(self.tmp), "ANDROMEDA_OLLAMA_BASE_URL": f"http://127.0.0.1:{self.port_ollama}", "ANDROMEDA_SESSION_TOKEN": "qa10",
               "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}
        # Como el autouse `_sin_ollama_del_equipo` de conftest, pero en el proceso hijo: sin esto, con el Ollama falso caído el
        # descubridor encontraba el Ollama REAL del Mac (127.0.0.1:11434), se quedaba con él y, al volver el falso, `falso:1b`
        # salía «absent». Solo se sustituyen las URLs candidatas; uvicorn arranca igual que con `-m uvicorn main:app`.
        arranque = ("import sys, uvicorn, app.ollama_resolver as r; r.CANDIDATE_URLS[:] = ['http://127.0.0.1:9']; "
                    "uvicorn.run('main:app', port=int(sys.argv[1]))")
        self.proc = subprocess.Popen([sys.executable, "-c", arranque, str(self.port)], cwd=ROOT / "backend", env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(240):
            try:
                httpx.get(f"http://127.0.0.1:{self.port}/api/chats", headers=TOK, timeout=2, trust_env=False)
                return
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        raise RuntimeError("el backend no arrancó")

    def backend_off(self, kill=False):
        (self.proc.kill if kill else self.proc.terminate)()
        self.proc.wait(15)

    def get(self, path, **kw):
        return httpx.get(f"http://127.0.0.1:{self.port}{path}", headers=TOK, timeout=20, trust_env=False, **kw)

    def req(self, method, path, **kw):
        return httpx.request(method, f"http://127.0.0.1:{self.port}{path}", headers=TOK, timeout=20, trust_env=False, **kw)

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        if self.srv:
            self.ollama_off()


@pytest.fixture
def stack(tmp_path):
    s = _Stack(tmp_path)
    yield s
    s.close()


def test_r1_ollama_cae_y_vuelve_el_estado_lo_refleja_y_el_chat_se_recupera(stack):
    stack.ollama_on()
    stack.backend_on()
    ok = stack.get("/api/inference/state", params={"model": "falso:1b"}).json()
    assert ok["state"] == "ready", ok
    stack.ollama_off()                                                                  # el proveedor cae
    caido = stack.get("/api/inference/state", params={"model": "falso:1b"}).json()
    assert caido["state"] in ("absent", "error") and caido["cause"] in ("provider_down", "provider_error") and caido["action"] in ("start_provider", "retry")
    r = stack.req("POST", "/api/chat", json={"prompt": "hola", "stream": True, "model": "falso:1b", "incognito": True})
    assert r.status_code < 500 or r.status_code == 503, r.text[:200]                    # error controlado, el backend sigue vivo
    assert stack.get("/api/chats").status_code == 200
    stack.ollama_on()                                                                   # vuelve
    assert stack.get("/api/inference/state", params={"model": "falso:1b"}).json()["state"] == "ready"
    from app.ollama_resolver import _FAILURE_CACHE_S                                       # tras volver, el chat se recupera en ≤ esa ventana
    t0, r = time.monotonic(), None
    while time.monotonic() - t0 < _FAILURE_CACHE_S + 5:
        r = stack.req("POST", "/api/chat", json={"prompt": "hola", "stream": True, "model": "falso:1b", "incognito": True})
        if "ollama_unreachable" not in r.text:
            break
        time.sleep(0.5)
    assert r.status_code == 200 and "t0" in r.text and "[DONE]" in r.text, r.text[:300]
    assert time.monotonic() - t0 <= _FAILURE_CACHE_S + 3


def test_r2_backend_reiniciado_conserva_chats_y_ajustes(stack):
    stack.ollama_on()
    stack.backend_on()
    assert stack.req("PUT", "/api/chats/c1", json=_conv(1)).status_code == 200
    assert stack.req("POST", "/api/chats/c1/messages", json={"role": "user", "content": "otro"}).status_code == 200
    assert stack.req("PUT", "/api/uistate/andromeda_theme", json={"value": "dark"}).status_code == 200
    stack.backend_off(kill=True)                                                        # caída sin cierre limpio
    stack.backend_on()
    c = stack.get("/api/chats/c1").json()
    msgs = (c.get("conversation") or c)["messages"]
    assert len(msgs) == 4 and msgs[-1]["content"] == "otro"
    assert stack.get("/api/uistate/andromeda_theme").json()["value"] == "dark"
    stack.backend_off()
    stack.backend_on()                                                                  # y tras un reinicio limpio
    assert stack.get("/api/uistate/andromeda_theme").json()["value"] == "dark"


# ── R3: archivo de estado corrupto ───────────────────────────────────────────────────────────────────────────────────────
def test_r3_ui_state_corrupto_arranca_y_conserva_una_copia_del_original(tmp_path, monkeypatch):
    d = tmp_path / "d"
    d.mkdir()
    corrupto = '{"andromeda_theme": "dark", "andromeda_lang": "es"'                       # cortado a mitad (apagón)
    (d / "ui_state.json").write_text(corrupto, encoding="utf-8")
    with _app(tmp_path, monkeypatch)[0] as c:
        assert c.get("/api/uistate").status_code == 200                                 # arranca y responde
        assert c.put("/api/uistate/andromeda_theme", json={"value": "light"}).status_code == 200
        assert c.get("/api/uistate/andromeda_theme").json()["value"] == "light"
    copias = sorted(d.glob("ui_state.json.corrupt-*"))
    assert len(copias) == 1 and copias[0].read_text(encoding="utf-8") == corrupto        # el original NO se pierde al guardar
    assert json.loads((d / "ui_state.json").read_text())["andromeda_theme"] == "light"


def test_r3_base_de_chats_corrupta_no_tumba_el_arranque_y_queda_en_solo_lectura(tmp_path, monkeypatch):
    d = tmp_path / "d"
    d.mkdir()
    (d / "chats.db").write_bytes(b"esto no es sqlite" * 50)
    with _app(tmp_path, monkeypatch)[0] as c:                                           # no lanza
        assert c.get("/api/health").status_code in (200, 503)
        assert getattr(c.app.state, "read_only_reason", None), "debe avisar del modo solo lectura"
    assert (d / "chats.db").read_bytes().startswith(b"esto no es sqlite")               # el archivo roto no se destruye


# ── R4: disco casi lleno ─────────────────────────────────────────────────────────────────────────────────────────────────
def test_r4_disco_lleno_al_guardar_ajustes_deja_el_valor_anterior_y_no_basura(tmp_path, monkeypatch):
    from app.core import fsutil
    with _app(tmp_path, monkeypatch)[0] as c:
        assert c.put("/api/uistate/k", json={"value": "uno"}).status_code == 200
        monkeypatch.setattr(fsutil.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError(errno.ENOSPC, "No space left on device")))
        try:
            r = c.put("/api/uistate/k", json={"value": "dos"})
            assert r.status_code >= 500
        except OSError:
            pass                                                                        # la excepción llega al cliente de pruebas
        monkeypatch.undo()
    estado = json.loads((tmp_path / "d" / "ui_state.json").read_text())
    assert estado["k"] == "uno"
    assert not list((tmp_path / "d").glob(".ui_state.json.*.tmp"))


def test_r4_disco_lleno_al_exportar_no_deja_una_copia_a_medias(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch)[0] as c:
        c.app.state.chat_store.upsert_conversation(_conv(1))

        def lleno(self, *a, **k):
            raise OSError(errno.ENOSPC, "No space left on device")
        monkeypatch.setattr(zipfile.ZipFile, "writestr", lleno)
        try:
            r = c.post("/api/backup/export")
            assert r.status_code >= 400
        except OSError:
            pass                                                                        # la excepción llega al cliente de pruebas
        monkeypatch.undo()
        restos = [p.name for p in (tmp_path / "d" / "backups").glob("*") if p.name.startswith(("andromeda-backup", ".")) or p.suffix in (".zip", ".tmp")]
        assert restos == [], restos                                                     # ni .zip a medias ni .tmp
        assert c.app.state.chat_store.count() == 1                                      # y los datos originales siguen ahí
        assert c.post("/api/backup/export").status_code == 200                          # liberado el espacio, se puede volver a copiar


# ── R5: actualización desde 1.1 con datos anonimizados ───────────────────────────────────────────────────────────────────
def _datos_1_1(d: Path, n_conv=6, n_msg=8):
    """Carpeta de datos con la forma de 1.1: SIN chats.db, conversaciones dentro de ui_state.json (clave histórica) y ajustes."""
    d.mkdir(parents=True, exist_ok=True)
    convs = [_conv(i, n_msg) for i in range(n_conv)]
    convs[2]["messages"][1]["content"] = "ñandú — 日本語 — emoji 🚀 — \"comillas\"\nsalto"          # caracteres no ASCII
    (d / "ui_state.json").write_text(json.dumps({"andromeda_conversations": convs, "andromeda_theme": "dark", "andromeda_lang": "ca",
                                                 "onboarding_done": "true"}, ensure_ascii=False), encoding="utf-8")
    return convs


def test_r5_actualizacion_desde_1_1_migra_sin_perdida_y_con_copia_previa(tmp_path, monkeypatch):
    d = tmp_path / "d"
    originales = _datos_1_1(d)
    with _app(tmp_path, monkeypatch)[0] as c:
        cs = c.app.state.chat_store
        assert cs.count() == len(originales) and not getattr(c.app.state, "read_only_reason", None)
        for o in originales:
            got = cs.get(o["id"])
            assert [(m["role"], m["content"]) for m in got["messages"]] == [(m["role"], m["content"]) for m in o["messages"]]
            assert got["title"] == o["title"]
        ui = c.get("/api/uistate").json()["state"]
        assert ui["andromeda_theme"] == "dark" and ui["andromeda_lang"] == "ca" and ui["onboarding_done"] == "true"
    copias = list((d / "backups").glob("*ui_state.json"))
    assert copias and len(json.loads(copias[0].read_text())["andromeda_conversations"]) == len(originales)   # copia previa íntegra
    assert sqlite3.connect(d / "chats.db").execute("PRAGMA user_version").fetchone()[0] >= 1


def test_r5_segundo_arranque_tras_migrar_no_duplica_ni_pierde(tmp_path, monkeypatch):
    d = tmp_path / "d"
    originales = _datos_1_1(d)
    for _ in range(3):
        with _app(tmp_path, monkeypatch)[0] as c:
            assert c.app.state.chat_store.count() == len(originales)


def test_r5_migracion_interrumpida_antes_de_importar_se_reintenta(tmp_path, monkeypatch):
    """Si el proceso muere tras crear la base pero antes de importar, el JSON sigue intacto y el siguiente arranque importa."""
    d = tmp_path / "d"
    originales = _datos_1_1(d)
    from app.chats import store as st
    real = st.import_legacy_ui_state
    monkeypatch.setattr(st, "import_legacy_ui_state", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("caída simulada")))
    with _app(tmp_path, monkeypatch)[0] as c:
        assert c.app.state.read_only_reason and c.app.state.chat_store.count() == 0
    assert len(json.loads((d / "ui_state.json").read_text())["andromeda_conversations"]) == len(originales)
    monkeypatch.setattr(st, "import_legacy_ui_state", real)
    with _app(tmp_path, monkeypatch)[0] as c:
        assert c.app.state.chat_store.count() == len(originales)


# ── R6: restauración de copia ────────────────────────────────────────────────────────────────────────────────────────────
def test_r6_copia_y_restauracion_en_otra_instalacion_sin_perdida(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch, "a")[0] as c:
        for i in range(3):
            c.app.state.chat_store.upsert_conversation(_conv(i))
        info = c.post("/api/backup/export").json()
    with _app(tmp_path, monkeypatch, "b")[0] as c2:
        c2.app.state.chat_store.upsert_conversation(_conv(99))                           # dato propio: la restauración no lo borra
        rep = c2.post("/api/backup/inspect", files={"file": ("copia.zip", Path(info["path"]).read_bytes(), "application/zip")}).json()
        assert rep["ok"] and rep["conversations"]["nuevas"] == 3
        res = c2.post("/api/backup/restore", json={"name": rep["name"]}).json()
        assert res["ok"] and res["conversations"] == 3 and res["safety_copy"].endswith(".zip")   # copia de seguridad previa a restaurar
        cs = c2.app.state.chat_store
        assert {x["id"] for x in cs.list_conversations()} == {"c0", "c1", "c2", "c99"}
        for i in range(3):
            assert [m["content"] for m in cs.get(f"c{i}")["messages"]] == [m["content"] for m in _conv(i)["messages"]]


def test_r6_copia_alterada_se_rechaza_y_no_escribe_nada(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch, "a")[0] as c:
        c.app.state.chat_store.upsert_conversation(_conv(1))
        info = c.post("/api/backup/export").json()
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(info["path"]) as zin, zipfile.ZipFile(buf, "w") as zout:
        for i in zin.infolist():
            datos = zin.read(i.filename)
            if i.filename == "conversations.json":
                datos = datos.replace(b"mensaje 0", b"MENSAJE X")
            zout.writestr(i.filename, datos)
    with _app(tmp_path, monkeypatch, "b")[0] as c2:
        r = c2.post("/api/backup/inspect", files={"file": ("x.zip", buf.getvalue(), "application/zip")})
        assert r.status_code == 422 and "hash" in r.json()["error"]
        assert c2.app.state.chat_store.count() == 0


def test_r6_archivo_que_no_es_una_copia_se_rechaza(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch)[0] as c:
        r = c.post("/api/backup/inspect", files={"file": ("x.zip", b"no soy un zip" * 20, "application/zip")})
        assert 400 <= r.status_code < 500


# ── R7: anonimizador de datos reales (para probar la migración con datos reales sin exponerlos) ───────────────────────
def test_r7_anonimizador_conserva_la_forma_y_borra_el_contenido(tmp_path):
    import qa10_anonimizar as an
    d = tmp_path / "real"
    d.mkdir()
    (d / "ui_state.json").write_text(json.dumps({"andromeda_conversations": [{"id": "x", "title": "Mi cuenta del banco ES12 3456",
                                       "messages": [{"role": "user", "content": "Mi DNI es 12345678Z y vivo en Calle Mayor 3"}]}],
                                       "andromeda_theme": "dark", "token": "sk-secreto"}), encoding="utf-8")
    out = tmp_path / "anon"
    an.anonimizar(d, out)
    t = (out / "ui_state.json").read_text(encoding="utf-8")
    for dato in ("12345678Z", "Calle Mayor", "banco", "ES12", "sk-secreto"):
        assert dato not in t
    j = json.loads(t)
    m = j["andromeda_conversations"][0]["messages"][0]
    assert m["role"] == "user" and len(m["content"]) == len("Mi DNI es 12345678Z y vivo en Calle Mayor 3")
    assert j["andromeda_theme"] == "dark" and j["token"] != "sk-secreto"
    assert an.anonimizar(d, out) == an.anonimizar(d, out)                                # determinista
    assert (d / "ui_state.json").read_text(encoding="utf-8") != t                        # el original no se toca
