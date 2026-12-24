"""NEW-12 — Acceso desde mensajería (Telegram, long polling). Servidor de Bot API SIMULADO: sin red real ni mensajes reales.

Aceptación: suplantación, mensaje repetido, canal revocado, usuario distinto en grupo, archivo hostil; reconectar no ejecuta de
nuevo una orden; eliminar el canal no daña la aplicación local.
"""
import asyncio
import json

import pytest

from app.core import telegram as T
from tests.test_new16_correo import DictSecrets

TOKEN = "123456789:" + "A" * 35
PAU = {"id": 111, "is_bot": False, "first_name": "Pau"}
OTRO = {"id": 222, "is_bot": False, "first_name": "Otro"}


class FakeBot:
    def __init__(self):
        self.updates, self.sent, self.calls, self.fail_send = [], [], [], False

    def __call__(self, method, params):
        self.calls.append((method, dict(params)))
        if method == "getUpdates":
            return {"ok": True, "result": [u for u in self.updates if u["update_id"] >= params["offset"]]}
        if method == "sendMessage":
            if self.fail_send:
                raise T.ChannelError("err.tg_network")
            self.sent.append((params["chat_id"], params["text"]))
            return {"ok": True}
        raise AssertionError(method)


def _msg(uid, text, chat_id=111, user=PAU, ctype="private", mid=None, **extra):
    return {"update_id": uid, "message": {"message_id": mid or uid, "chat": {"id": chat_id, "type": ctype}, "from": user,
                                          "text": text, **extra}}


@pytest.fixture
def ch(tmp_path):
    bot, ejecutadas = FakeBot(), []

    async def ex(task):
        ejecutadas.append(task)
        return "hecho: " + task["prompt"]
    c = T.TelegramChannel(tmp_path, api=bot, executor=ex, secrets_backend=DictSecrets())
    c.bot, c.ran = bot, ejecutadas
    return c


def _run(coro):
    return asyncio.run(coro)


def _emparejar(ch, chat_id=111, user=PAU, ctype="private", uid=1):
    ch.set_token(TOKEN)
    ch.configure({"enabled": True})
    code = ch.start_pairing()["code"]
    ch.bot.updates.append(_msg(uid, f"/pair {code}", chat_id=chat_id, user=user, ctype=ctype))
    _run(ch.poll_once())
    assert ch.bot.sent == [(chat_id, T.PAIRED_REPLY)]
    ch.bot.sent.clear()
    return code


def test_apagado_por_defecto_y_token_fuera_del_estado(ch, tmp_path):
    assert ch.public()["enabled"] is False and ch.public()["permissions"] == {"files": False, "terminal": False, "connectors": False}
    assert _run(ch.poll_once()) == {"skipped": True} and ch.bot.calls == []
    with pytest.raises(T.ChannelError):
        ch.configure({"enabled": True})                                    # sin token no se enciende
    ch.set_token(TOKEN)
    assert TOKEN not in (tmp_path / "channels" / "telegram.json").read_text()
    assert TOKEN not in json.dumps(ch.public())


def test_emparejamiento_codigo_un_solo_uso(ch):
    code = _emparejar(ch)
    assert ch.public()["paired"][0]["chat_id"] == 111 and ch.public()["pairing"] is None
    ch.bot.updates.append(_msg(2, f"/pair {code}", chat_id=999, user={"id": 999, "first_name": "X"}))
    _run(ch.poll_once())
    assert [p["chat_id"] for p in ch.public()["paired"]] == [111]          # el código ya no sirve


def test_fuerza_bruta_del_codigo_limitada(ch):
    ch.set_token(TOKEN)
    ch.configure({"enabled": True})
    code = ch.start_pairing()["code"]
    for i in range(T.MAX_PAIR_FAILS):
        assert ch.ingest(_msg(10 + i, "/pair ZZZZZZZZ", chat_id=5, user={"id": 5})) == "pair_failed"
    assert ch.ingest(_msg(20, f"/pair {code}", chat_id=5, user={"id": 5})) == "pair_failed"


def test_suplantacion_y_no_emparejados_se_ignoran(ch):
    _emparejar(ch)
    # chat emparejado, otro remitente (suplantación) / remitente emparejado, otro chat / bot
    assert ch.ingest(_msg(5, "borra todo", chat_id=111, user=OTRO)) == "ignored"
    assert ch.ingest(_msg(6, "hola", chat_id=333, user=PAU)) == "ignored"
    assert ch.ingest(_msg(7, "hola", user={"id": 111, "is_bot": True})) == "ignored"
    _run(ch.execute_pending())
    assert ch.ran == [] and ch.bot.sent == []                              # sin respuesta: no se delata


def test_mensaje_repetido_y_reconectar_no_reejecuta(ch, tmp_path):
    _emparejar(ch)
    ch.bot.updates.append(_msg(2, "resume mi día"))
    _run(ch.poll_once())
    assert len(ch.ran) == 1 and ch.bot.sent[-1] == (111, "hecho: resume mi día")
    # El servidor reentrega el mismo update (reconexión) y el mismo mensaje con otro update_id
    assert ch.ingest(_msg(2, "resume mi día")) == "replay"
    assert ch.ingest(_msg(3, "resume mi día", mid=2)) == "replay"
    # Reinicio: canal nuevo sobre el mismo disco
    ch2 = T.TelegramChannel(tmp_path, api=ch.bot, executor=ch.executor, secrets_backend=ch._secrets)
    ch2.recover()
    _run(ch2.poll_once())
    assert len(ch.ran) == 1
    assert ch.bot.calls[-1][0] in ("getUpdates", "sendMessage")
    assert [c for c in ch.bot.calls if c[0] == "getUpdates"][-1][1]["offset"] == 4


def test_entrega_separada_de_ejecucion(ch):
    _emparejar(ch)
    ch.bot.fail_send = True
    ch.bot.updates.append(_msg(2, "tarea"))
    _run(ch.poll_once())
    assert len(ch.ran) == 1 and ch.bot.sent == []
    ch.bot.fail_send = False
    _run(ch.deliver_pending())
    assert ch.bot.sent[-1] == (111, "hecho: tarea") and len(ch.ran) == 1  # entregar no re-ejecuta


def test_interrumpida_no_se_repite(ch):
    _emparejar(ch)
    ch.ingest(_msg(2, "algo"))
    d = ch.load()
    d["tasks"][-1]["state"] = "running"
    ch.save(d)
    ch.recover()
    _run(ch.execute_pending())
    assert ch.ran == [] and ch.load()["tasks"][-1]["error"] == "interrupted"


def test_grupo_solo_usuarios_emparejados(ch):
    _emparejar(ch)
    assert ch.ingest(_msg(3, "hola", chat_id=-500, ctype="group")) == "ignored"   # grupos apagados
    ch.configure({"groups": True})
    code = ch.start_pairing()["code"]
    assert ch.ingest(_msg(4, f"/pair {code}", chat_id=-500, ctype="group")) == "paired"
    assert ch.ingest(_msg(5, "hazlo", chat_id=-500, user=OTRO, ctype="group")) == "ignored"
    assert ch.ingest(_msg(6, "hazlo", chat_id=-500, user=PAU, ctype="group")) == "queued"


def test_archivo_hostil_no_se_descarga(ch):
    _emparejar(ch)
    hostil = {"file_id": "x", "file_name": "../../.ssh/authorized_keys\x00.exe", "file_size": 10}
    assert ch.ingest(_msg(2, "", document=hostil)) == "attachment"
    t = ch.load()["tasks"][-1]
    assert t["state"] == "rejected" and t["error"] == "attachments_disabled" and "/" not in t["attachment"]["name"]
    _run(ch.execute_pending())
    assert ch.ran == [] and not any(c[0] == "getFile" for c in ch.bot.calls)


def test_cuotas(ch):
    _emparejar(ch)
    ch.configure({"per_minute": 2})
    r = [ch.ingest(_msg(10 + i, f"m{i}")) for i in range(3)]
    assert r == ["queued", "queued", "quota"]


def test_permisos_propios_del_canal(ch):
    _emparejar(ch)
    ch.ingest(_msg(2, "lee el informe"))
    assert ch.task_spec(ch.load()["tasks"][-1])["tools"] == "none"
    with pytest.raises(T.ChannelError):
        ch.configure({"permissions": {"terminal": True}})
    ch.configure({"permissions": {"files": True}})
    assert ch.task_spec(ch.load()["tasks"][-1])["tools"] == "read"


def test_canal_revocado(ch):
    _emparejar(ch)
    ch.revoke()
    assert ch.public()["paired"] == [] and ch.public()["enabled"] is False
    assert ch.ingest(_msg(9, "hola")) == "ignored"
    with pytest.raises(T.ChannelError):
        _run(ch.call("sendMessage", {"chat_id": 111, "text": "x"}))
    assert ch._secrets.d == {}


def test_red_real_pasa_por_netpolicy(tmp_path):
    """Sin api simulada: la llamada va por safe_fetch/netpolicy; con «Sin red» falla antes de conectar (no hay red en la prueba)."""
    from app.core.netpolicy import policy
    c = T.TelegramChannel(tmp_path, secrets_backend=DictSecrets())
    c.set_token(TOKEN)
    policy.set_offline(True)
    try:
        with pytest.raises(T.ChannelError) as e:
            _run(c.call("getMe", {}))
        assert e.value.key == "err.tg_network" and TOKEN not in str(e.value.__cause__)
    finally:
        policy.set_offline(None)


def test_rutas_http_y_eliminar_no_dana_la_app(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    from app.routes import channels as R
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    sec = DictSecrets()
    monkeypatch.setattr(R, "_ch", lambda: T.TelegramChannel(tmp_path, secrets_backend=sec))
    (tmp_path / "otro.json").write_text("{}")
    app = create_app()
    # Lite no monta el adaptador de mensajería. Probamos su contrato con los middlewares reales.
    app.include_router(R.router, prefix="/api/channels")
    with TestClient(app) as c:
        assert c.get("/api/channels/telegram").json()["enabled"] is False
        assert c.put("/api/channels/telegram", json={"enabled": True}).json()["error_key"] == "err.tg_no_token"
        assert c.put("/api/channels/telegram/token", json={"token": "malo"}).json()["error_key"] == "err.tg_bad_token"
        assert c.put("/api/channels/telegram/token", json={"token": TOKEN}).json()["configured"] is True
        assert c.put("/api/channels/telegram", json={"enabled": True, "per_minute": 3}).json()["per_minute"] == 3
        code = c.post("/api/channels/telegram/pair").json()["pairing"]["code"]
        assert len(code) == 8
        assert c.delete("/api/channels/telegram/paired/111").status_code == 200
        assert c.post("/api/channels/telegram/revoke").json()["configured"] is False
        assert c.delete("/api/channels/telegram").json()["ok"] is True
        assert c.get("/api/commitments").status_code == 200                  # el resto de la app sigue
    assert (tmp_path / "otro.json").exists() and not (tmp_path / "channels" / "telegram.json").exists()
