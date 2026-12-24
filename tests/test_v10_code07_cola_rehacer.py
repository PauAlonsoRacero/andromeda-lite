"""CODE-07: la cola de rehacer de «volver a este punto» es persistente (disco, escritura atómica, 0600), sobrevive a un reinicio, caduca,
respeta incógnito = solo memoria y no escribe texto de mensajes en los registros."""
import json
import logging
import os
import stat

import pytest
from fastapi.testclient import TestClient

from app.code import rewind_queue as rq
from app.code.rewind_queue import QueueError, RewindQueueStore

SECRETO = "ESTO-ES-TEXTO-PRIVADO-DEL-USUARIO"


def _rec(n=3, cp=7, pre=12, **kw):
    base_cp = cp if isinstance(cp, int) and not isinstance(cp, bool) else 7
    msgs = [{"id": f"m{i}", "role": "user" if i % 2 == 0 else "assistant", "content": f"{SECRETO} {i}", "metadata": {"agent_cp": base_cp + i}} for i in range(n)]
    base = {"cp": cp, "pre_cp": pre, "fid": "abc123", "chat": True, "messages": msgs, "anchor": {"count": 2, "last_id": "p1"}}
    base.update(kw)
    return base


class Reloj:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def reloj():
    return Reloj()


@pytest.fixture
def store(tmp_path, reloj):
    return RewindQueueStore(tmp_path, now=reloj)


# ── persistencia y reinicio simulado ────────────────────────────────────────
def test_guardar_y_leer_conserva_los_mensajes_exactos(store):
    r = store.put("conv1", _rec())
    assert r["persisted"] is True and r["reason"] is None
    q = store.get("conv1")
    assert q["cp"] == 7 and q["pre_cp"] == 12 and q["fid"] == "abc123" and q["chat"] is True
    assert q["messages"] == _rec()["messages"] and q["anchor"] == {"count": 2, "last_id": "p1"}


def test_sobrevive_a_un_reinicio_del_servidor(tmp_path, reloj):
    RewindQueueStore(tmp_path, now=reloj).put("conv1", _rec())
    RewindQueueStore(tmp_path, now=reloj).put("conv2", _rec(cp=20, pre=30))
    reiniciado = RewindQueueStore(tmp_path, now=reloj)          # objeto nuevo, memoria vacía: solo queda el disco
    assert reiniciado.get("conv1")["messages"] == _rec()["messages"]
    assert reiniciado.get("conv2")["pre_cp"] == 30
    assert reiniciado.get("otra") is None


def test_el_archivo_es_json_valido_privado_y_sin_temporales(tmp_path, store):
    store.put("conv1", _rec())
    f = tmp_path / "rewind_queue.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    assert d["version"] == 1 and list(d["queues"]) == ["conv1"]
    if os.name != "nt":
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["rewind_queue.json"]      # ningún .tmp suelto


def test_escritura_atomica_si_falla_el_volcado_queda_el_archivo_anterior(tmp_path, store, monkeypatch):
    store.put("conv1", _rec())
    antes = (tmp_path / "rewind_queue.json").read_bytes()

    def rota(*a, **k):
        raise OSError("disco lleno")
    monkeypatch.setattr(os, "replace", rota)
    with pytest.raises(OSError):
        store.put("conv2", _rec())
    monkeypatch.undo()
    assert (tmp_path / "rewind_queue.json").read_bytes() == antes
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
    assert RewindQueueStore(tmp_path, now=store._now).get("conv1") is not None


def test_archivo_corrupto_no_rompe_nada_y_se_recupera_al_guardar(tmp_path, store):
    (tmp_path / "rewind_queue.json").write_text("{esto no es json", encoding="utf-8")
    assert store.get("conv1") is None
    assert store.put("conv1", _rec())["persisted"] is True
    assert store.get("conv1") is not None
    (tmp_path / "rewind_queue.json").write_text(json.dumps({"version": 99, "queues": {"c": {}}}), encoding="utf-8")
    assert store.get("c") is None


def test_una_cola_por_conversacion_y_la_nueva_sustituye(store):
    store.put("conv1", _rec(cp=1))
    store.put("conv1", _rec(cp=2, pre=None, chat=False, messages=[]))
    q = store.get("conv1")
    assert q["cp"] == 2 and q["pre_cp"] is None and q["chat"] is False and q["messages"] == []


def test_borrar_y_borrar_lo_inexistente(tmp_path, store):
    store.put("conv1", _rec())
    assert store.delete("conv1") is True and store.get("conv1") is None
    assert not (tmp_path / "rewind_queue.json").exists()          # sin colas no deja archivo
    assert store.delete("conv1") is False


# ── caducidad y topes ───────────────────────────────────────────────────────
def test_caduca_a_los_7_dias(store, reloj):
    store.put("conv1", _rec())
    reloj.t += rq.TTL_S - 1
    assert store.get("conv1") is not None
    reloj.t += 2
    assert store.get("conv1") is None


def test_lo_caducado_se_purga_al_guardar_otra_y_con_purge(tmp_path, store, reloj):
    store.put("vieja", _rec())
    reloj.t += rq.TTL_S + 5
    store.put("nueva", _rec())
    assert list(json.loads((tmp_path / "rewind_queue.json").read_text())["queues"]) == ["nueva"]
    reloj.t += rq.TTL_S + 5
    assert store.purge() == 1 and not (tmp_path / "rewind_queue.json").exists()


def test_tras_reiniciar_lo_caducado_tampoco_vuelve(tmp_path, reloj):
    RewindQueueStore(tmp_path, now=reloj).put("c", _rec())
    reloj.t += rq.TTL_S + 1
    assert RewindQueueStore(tmp_path, now=reloj).get("c") is None


def test_maximo_de_colas_expulsa_la_mas_antigua(store, reloj):
    for i in range(rq.MAX_QUEUES + 3):
        reloj.t += 1
        store.put(f"c{i}", _rec())
    vivas = [f"c{i}" for i in range(rq.MAX_QUEUES + 3) if store.get(f"c{i}")]
    assert len(vivas) == rq.MAX_QUEUES and "c0" not in vivas and f"c{rq.MAX_QUEUES + 2}" in vivas


def test_cola_demasiado_grande_no_se_guarda_pero_quita_la_anterior(tmp_path, store):
    store.put("c", _rec())
    enorme = _rec(messages=[{"id": "x", "role": "user", "content": "a" * (rq.MAX_BYTES + 10)}])
    r = store.put("c", enorme)
    assert r["persisted"] is False and r["reason"] == "too_large"
    assert store.get("c") is None, "la cola vieja ya no vale: no se deja una cola desfasada"


# ── incógnito: solo memoria ─────────────────────────────────────────────────
def test_incognito_no_escribe_nada_en_disco(tmp_path, store):
    r = store.put("conv-inc", _rec(), incognito=True)
    assert r["persisted"] is False and r["reason"] == "incognito"
    assert list(tmp_path.iterdir()) == []                          # ni archivo ni temporal
    assert store.get("conv-inc")["messages"] == _rec()["messages"]       # pero se puede rehacer en esta sesión
    assert RewindQueueStore(tmp_path).get("conv-inc") is None            # un «reinicio» la pierde


def test_incognito_no_deja_texto_en_disco_aunque_haya_otras_colas(tmp_path, store):
    store.put("normal", _rec())
    store.put("conv-inc", _rec(messages=[{"id": "z", "role": "user", "content": "SOLO-INCOGNITO"}], chat=True), incognito=True)
    assert "SOLO-INCOGNITO" not in (tmp_path / "rewind_queue.json").read_text(encoding="utf-8")
    assert store.delete("conv-inc") is True and store.get("conv-inc") is None


def test_incognito_sustituye_la_cola_guardada_de_esa_conversacion(tmp_path, store, reloj):
    store.put("c", _rec(cp=1))
    store.put("c", _rec(cp=2), incognito=True)
    assert not (tmp_path / "rewind_queue.json").exists()               # la de disco ya no vale y no queda ninguna otra
    assert store.get("c")["cp"] == 2
    store.put("c", _rec(cp=3))                                         # al volver a modo normal, la de disco manda y la de memoria se retira
    assert store._mem == {} and RewindQueueStore(tmp_path, now=reloj).get("c")["cp"] == 3


def test_incognito_caduca_tambien(store, reloj):
    store.put("c", _rec(), incognito=True)
    reloj.t += rq.TTL_S + 1
    assert store.get("c") is None


# ── validación ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("conv,rec", [
    ("", _rec()), ("x" * 201, _rec()), ("a\0b", _rec()), ("c", "no es un dict"), ("c", _rec(cp=-1)), ("c", _rec(cp="7")), ("c", _rec(cp=True)),
    ("c", _rec(pre=-3)), ("c", _rec(pre="x")), ("c", _rec(fid="")), ("c", _rec(fid="f" * 65)), ("c", _rec(messages="no")),
    ("c", _rec(messages=[1, 2])), ("c", _rec(messages=[{}] * (rq.MAX_MESSAGES + 1))), ("c", _rec(anchor={"count": -1, "last_id": None})),
    ("c", _rec(anchor={"count": "2"})), ("c", _rec(anchor={"count": 1, "last_id": 5})), ("c", _rec(chat=True, messages=[])),
])
def test_validacion_rechaza_entradas_malas(store, conv, rec):
    with pytest.raises(QueueError):
        store.put(conv, rec)


def test_solo_codigo_sin_mensajes_tambien_se_guarda(store):
    store.put("c", {"cp": 4, "pre_cp": 9, "chat": False, "messages": []})
    q = store.get("c")
    assert q["chat"] is False and q["pre_cp"] == 9 and q["anchor"] == {"count": 0, "last_id": None}


# ── privacidad en los registros ─────────────────────────────────────────────
def test_los_registros_no_llevan_texto_de_mensajes_ni_el_id_de_la_conversacion(tmp_path, store, caplog):
    caplog.set_level(logging.DEBUG, logger="andromeda.rewind_queue")
    store.put("conversacion-secreta-42", _rec())
    (tmp_path / "rewind_queue.json").write_text("{" + SECRETO, encoding="utf-8")        # fuerza la rama de archivo ilegible
    store.get("conversacion-secreta-42")
    store.put("conversacion-secreta-42", _rec(messages=[{"id": "x", "role": "user", "content": SECRETO * 100000}]))
    texto = "\n".join(r.getMessage() for r in caplog.records)
    assert texto and SECRETO not in texto and "conversacion-secreta-42" not in texto


# ── HTTP ────────────────────────────────────────────────────────────────────
def _app(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0"))
    (tmp_path / "ws0").mkdir(exist_ok=True)
    from app import create_app
    from app.routes import code
    code._RQ.clear()
    return create_app()


def _cliente(app):
    c = TestClient(app, base_url="http://127.0.0.1:8771")
    return c, {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}


def test_http_ciclo_completo_y_reinicio_del_servidor(tmp_path, monkeypatch):
    from app.routes import code
    app = _app(tmp_path, monkeypatch)
    c, h = _cliente(app)
    with c:
        assert c.get("/api/code/rewind-queue/conv-1").json() == {"queue": None}
        r = c.put("/api/code/rewind-queue/conv-1", headers=h, json=_rec())
        assert r.status_code == 200 and r.json()["persisted"] is True and r.json()["success"] is True
        assert c.get("/api/code/rewind-queue/conv-1").json()["queue"]["messages"] == _rec()["messages"]
    # «reinicio»: se tira la app y la caché de almacenes; solo queda lo que hay en disco
    code._RQ.clear()
    app2 = _app(tmp_path, monkeypatch)
    c2, h2 = _cliente(app2)
    with c2:
        q = c2.get("/api/code/rewind-queue/conv-1").json()["queue"]
        assert q["cp"] == 7 and q["pre_cp"] == 12 and q["messages"] == _rec()["messages"]
        assert c2.delete("/api/code/rewind-queue/conv-1", headers=h2).json()["deleted"] is True
        assert c2.get("/api/code/rewind-queue/conv-1").json() == {"queue": None}
        assert c2.delete("/api/code/rewind-queue/conv-1", headers=h2).json()["deleted"] is False


def test_http_incognito_nunca_toca_el_disco_y_se_pierde_al_reiniciar(tmp_path, monkeypatch):
    from app.routes import code
    app = _app(tmp_path, monkeypatch)
    c, h = _cliente(app)
    with c:
        r = c.put("/api/code/rewind-queue/inc", headers=h, json={**_rec(), "incognito": True})
        assert r.status_code == 200 and r.json()["persisted"] is False and r.json()["reason"] == "incognito"
        assert c.get("/api/code/rewind-queue/inc").json()["queue"]["cp"] == 7
        datos = tmp_path / "datos"
        assert not (datos / "rewind_queue.json").exists()
        assert SECRETO not in "".join(p.read_text(errors="ignore") for p in datos.rglob("*") if p.is_file() and p.suffix in (".json", ".txt", ".log"))
    code._RQ.clear()
    app2 = _app(tmp_path, monkeypatch)
    c2, _h2 = _cliente(app2)
    with c2:
        assert c2.get("/api/code/rewind-queue/inc").json() == {"queue": None}


def test_http_exige_token_para_escribir_y_valida(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    c, h = _cliente(app)
    with c:
        sin = {"X-Andromeda-Token": ""}                                  # conftest inyecta el token por defecto: se anula
        assert c.put("/api/code/rewind-queue/c", headers=sin, json=_rec()).status_code == 403
        assert c.delete("/api/code/rewind-queue/c", headers=sin).status_code == 403
        assert c.get("/api/code/rewind-queue/c", headers={"Host": "evil.example.com"}).status_code == 403
        assert c.put("/api/code/rewind-queue/c", headers=h, json={"cp": "x"}).status_code == 400
        assert c.put("/api/code/rewind-queue/c", headers=h, json=[1, 2]).status_code == 400
        assert c.put("/api/code/rewind-queue/c", headers={**h, "Content-Type": "application/json"}, content=b"no json").status_code == 400
        assert c.get("/api/code/rewind-queue/c").json() == {"queue": None}
