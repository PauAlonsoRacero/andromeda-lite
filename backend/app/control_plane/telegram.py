"""core/telegram.py — NEW-12: acceso desde mensajería (Telegram Bot API por long polling).

Decisión (docs/DECISIONES-maestro-ver4.2.md, 23 nov): Telegram con `getUpdates` (sin webhook: no abre puertos ni necesita
servidor público). Reglas:
  · Apagado por defecto. Token del bot en el almacén de secretos vía `core/credentials.Broker` (referencia opaca; nunca en
    prompts, instantáneas ni registros: `remember_live` lo rediacta).
  · Emparejamiento: código de un solo uso (10 min) que se ve en el escritorio; el usuario envía `/pair CÓDIGO` al bot. Máx. 5
    intentos fallidos por chat. Solo chats y usuarios emparejados (lista blanca de chat_id + user_id).
  · Grupos: desactivados por defecto; con ellos activos, solo responde a USUARIOS emparejados dentro de un grupo emparejado.
  · Anti-replay: `last_update_id` persistido ANTES de ejecutar; además, deduplicación por (chat_id, message_id). Reconectar o
    reiniciar no vuelve a ejecutar una orden.
  · Entrega separada de ejecución: cada mensaje aceptado se encola (`queued`) → se ejecuta una vez (`done`/`failed`) → la respuesta
    se entrega con reintentos propios (`delivered`); un fallo de entrega NO re-ejecuta.
  · Cuotas por chat (minuto/día). Adjuntos desactivados por defecto; nunca se descargan (solo nombre/tamaño saneados).
  · Permisos PROPIOS del canal: por defecto sin archivos, terminal ni conectores (no hereda los del escritorio). `files=True`
    da lectura de los archivos del proyecto (bucle de tareas desatendidas en solo lectura); terminal y conectores no existen
    para este canal en esta versión.
  · Revocar: borra el token, marca la referencia revocada y vacía la lista blanca. Eliminar el canal borra solo su archivo.
Toda la red pasa por `netpolicy` + `safe_fetch` (IP fijada, tope de tamaño y tiempo). P7a: los parámetros (texto de los mensajes,
chat_id, offset) viajan en el CUERPO de un POST (`safe_fetch.post`), nunca en la query de la URL.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
from pathlib import Path

API = "https://api.telegram.org"
TOKEN_KEY = "TELEGRAM_BOT_TOKEN"
PAIR_TTL = 600.0
MAX_PAIR_FAILS = 5
# Ola 6 (4-dic): además del tope por chat, un tope GLOBAL (un atacante con muchos chat_id esquivaría el de por chat): como mucho
# MAX_PAIR_FAILS_GLOBAL intentos fallidos entre TODOS los chats por ventana de PAIR_TTL; pasado el tope se rechaza todo `/pair`
# (incluso con un código correcto) hasta que acabe la ventana o la persona genere un código nuevo en el escritorio. También se
# limita el número de pares y el tamaño del registro de fallos por chat.
MAX_PAIR_FAILS_GLOBAL = 20
MAX_PAIRED = 10
MAX_FAIL_CHATS = 200
MAX_TEXT = 4000
PAIRED_REPLY = "Emparejado con Andromeda."
DEFAULTS = {"enabled": False, "ref": "", "groups": False, "attachments": False, "per_minute": 6, "per_day": 100,
            "permissions": {"files": False, "terminal": False, "connectors": False}, "paired": [], "last_update_id": 0,
            "pairing": None, "fails": {}, "pair_global": {"n": 0, "t": 0}, "tasks": [], "usage": {}}
_TOKEN_RE = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,64}$")


class ChannelError(Exception):
    def __init__(self, key: str):
        self.key = key
        super().__init__(key)


class TelegramChannel:
    def __init__(self, data_dir: Path | str, *, api=None, executor=None, secrets_backend=None, clock=time.time):
        self.dir = Path(data_dir)
        self.path = self.dir / "channels" / "telegram.json"
        self.clock = clock
        self._api = api                        # api(method, params) -> dict  (pruebas: servidor simulado)
        self.executor = executor               # async executor(task) -> str
        self._lock = threading.RLock()
        from app.core.mail import _StoreSecrets
        self._secrets = secrets_backend or _StoreSecrets()
        from app.security.credentials import Broker
        self.broker = Broker(self.dir / "credential_accounts.json", getter=self._secrets.get, clock=clock)

    # ── estado ───────────────────────────────────────────────────────────────────────────────────
    def load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        out = json.loads(json.dumps(DEFAULTS))
        out.update(d if isinstance(d, dict) else {})
        return out

    def save(self, d: dict) -> None:
        from app.platform_support.fsutil import atomic_write_json
        self.path.parent.mkdir(parents=True, exist_ok=True)
        d["tasks"] = d.get("tasks", [])[-200:]
        atomic_write_json(self.path, d, ensure_ascii=False, indent=1)

    def public(self) -> dict:
        d = self.load()
        p = d.get("pairing") or {}
        return {"enabled": d["enabled"], "configured": bool(d["ref"]), "groups": d["groups"], "attachments": d["attachments"],
                "per_minute": d["per_minute"], "per_day": d["per_day"], "permissions": d["permissions"],
                "paired": d["paired"], "pairing": {"code": p.get("code"), "expires_at": p.get("expires_at")} if p else None,
                "tasks": [{k: t.get(k) for k in ("id", "chat_id", "state", "ts", "error")} for t in d["tasks"][-30:]]}

    # ── configuración (solo la persona, desde la interfaz) ───────────────────────────────────────
    def set_token(self, token: str) -> None:
        token = str(token or "").strip()
        if not _TOKEN_RE.match(token):
            raise ChannelError("err.tg_bad_token")
        with self._lock:
            d = self.load()
            self._secrets.set(TOKEN_KEY, token)
            if d["ref"]:
                try:
                    self.broker.switch(d["ref"], key=TOKEN_KEY, label="telegram-bot")
                except Exception:                               # noqa: BLE001
                    d["ref"] = ""
            if not d["ref"]:
                d["ref"] = self.broker.connect("telegram", "telegram-bot", TOKEN_KEY).ref
            self.save(d)

    def configure(self, patch: dict) -> dict:
        with self._lock:
            d = self.load()
            for k in ("enabled", "groups", "attachments"):
                if k in patch:
                    d[k] = bool(patch[k])
            if d["enabled"] and not d["ref"]:
                raise ChannelError("err.tg_no_token")
            for k, hi in (("per_minute", 60), ("per_day", 2000)):
                if k in patch:
                    try:
                        d[k] = max(1, min(int(patch[k]), hi))
                    except (TypeError, ValueError):
                        raise ChannelError("err.invalid_request") from None
            if isinstance(patch.get("permissions"), dict):
                pm = patch["permissions"]
                d["permissions"]["files"] = bool(pm.get("files", d["permissions"]["files"]))
                if pm.get("terminal") or pm.get("connectors"):
                    raise ChannelError("err.tg_perm_unsupported")    # el canal no tiene terminal ni conectores
            self.save(d)
        return self.public()

    def start_pairing(self) -> dict:
        with self._lock:
            d = self.load()
            if not d["ref"]:
                raise ChannelError("err.tg_no_token")
            code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
            d["pairing"] = {"code": code, "expires_at": round(self.clock() + PAIR_TTL, 3)}
            d["pair_global"] = {"n": 0, "t": 0}                      # la persona, desde el escritorio, reabre el emparejamiento
            self.save(d)
        return d["pairing"]

    def unpair(self, chat_id: int) -> None:
        with self._lock:
            d = self.load()
            d["paired"] = [p for p in d["paired"] if p["chat_id"] != int(chat_id)]
            self.save(d)

    def revoke(self) -> None:
        with self._lock:
            d = self.load()
            if d["ref"]:
                try:
                    self.broker.revoke(d["ref"])
                except Exception:                               # noqa: BLE001
                    pass
            self._secrets.delete(TOKEN_KEY)
            d.update({"enabled": False, "paired": [], "pairing": None, "ref": ""})
            self.save(d)

    def delete(self) -> None:
        """Elimina el canal: token, referencia y su archivo. No toca nada más de la aplicación."""
        self.revoke()
        try:
            self.path.unlink()
        except OSError:
            pass

    # ── red ──────────────────────────────────────────────────────────────────────────────────────
    def _token(self, d: dict) -> str:
        from app.security.credentials import CredentialError
        try:
            return self.broker.resolve(d["ref"], decision="allow")
        except CredentialError:
            raise ChannelError("err.tg_revoked") from None

    async def call(self, method: str, params: dict) -> dict:
        d = self.load()
        if not d["ref"]:
            raise ChannelError("err.tg_no_token")
        if self._api is not None:
            self._token(d)                                         # un canal revocado no habla, ni siquiera con el simulado
            r = self._api(method, params)
            return await r if hasattr(r, "__await__") else r
        from app.core import safe_fetch
        from app.security.netpolicy import OfflineError
        url = f"{API}/bot{self._token(d)}/{method}"
        try:
            res = await safe_fetch.post(url, dict(params), deadline=float(params.get("timeout", 0)) + 15,
                                        allowed_ct=frozenset({"application/json"}))
        except (safe_fetch.FetchBlocked, OfflineError) as exc:
            from app.security.credentials import scrub
            raise ChannelError("err.tg_network") from type(exc)(scrub(str(exc)))
        try:
            return json.loads(res["body"])
        except ValueError:
            raise ChannelError("err.tg_malformed") from None

    # ── recepción ────────────────────────────────────────────────────────────────────────────────
    def _authorized(self, d: dict, chat: dict, user: dict) -> bool:
        cid, uid = chat.get("id"), user.get("id")
        if chat.get("type") == "private":
            return any(p["chat_id"] == cid and p["user_id"] == uid for p in d["paired"])
        if chat.get("type") in ("group", "supergroup"):
            if not d["groups"]:
                return False
            grupo = any(p["chat_id"] == cid for p in d["paired"])
            usuario = any(p["user_id"] == uid for p in d["paired"])
            return grupo and usuario
        return False

    def _quota_ok(self, d: dict, cid: int) -> bool:
        now = self.clock()
        u = d["usage"].setdefault(str(cid), [])
        u[:] = [t for t in u if now - t < 86400]
        if len(u) >= d["per_day"] or len([t for t in u if now - t < 60]) >= d["per_minute"]:
            return False
        u.append(round(now, 3))
        return True

    def ingest(self, update: dict) -> str:
        """Entrega: decide y ENCOLA (no ejecuta). Devuelve qué pasó: replay|ignored|paired|pair_failed|queued|quota|attachment."""
        with self._lock:
            d = self.load()
            if not d["enabled"]:
                return "ignored"
            uid = update.get("update_id")
            if not isinstance(uid, int) or uid <= d["last_update_id"]:
                return "replay"
            d["last_update_id"] = uid                               # persistido antes de nada: no se procesa dos veces
            m = update.get("message") or {}
            chat, user = m.get("chat") or {}, m.get("from") or {}
            res = self._classify(d, m, chat, user)
            self.save(d)
            return res

    def _classify(self, d: dict, m: dict, chat: dict, user: dict) -> str:
        if not m or not isinstance(chat.get("id"), int) or not isinstance(user.get("id"), int) or user.get("is_bot"):
            return "ignored"
        text = str(m.get("text") or "")
        if text.startswith("/pair"):
            return self._pair(d, chat, user, text)
        if not self._authorized(d, chat, user):
            return "ignored"                                        # sin respuesta: no se confirma que el bot existe
        key = f"{chat['id']}:{m.get('message_id')}"
        if any(t["id"] == key for t in d["tasks"]):
            return "replay"
        if not self._quota_ok(d, chat["id"]):
            return "quota"
        adj = [k for k in ("document", "photo", "audio", "voice", "video", "video_note", "sticker", "animation") if k in m]
        if adj:
            meta = m.get("document") or {}
            nombre = re.sub(r"[^\w.\- ]", "_", str(meta.get("file_name") or adj[0]))[:80]
            d["tasks"].append({"id": key, "chat_id": chat["id"], "state": "rejected", "ts": round(self.clock(), 3),
                               "error": "attachments_disabled" if not d["attachments"] else "attachments_not_downloaded",
                               "attachment": {"name": nombre, "size": int(meta.get("file_size") or 0)}, "reply": None})
            return "attachment"
        if not text.strip():
            return "ignored"
        d["tasks"].append({"id": key, "chat_id": chat["id"], "user_id": user["id"], "text": text[:MAX_TEXT], "state": "queued",
                           "ts": round(self.clock(), 3), "reply": None, "delivery_attempts": 0})
        return "queued"

    def _pair(self, d: dict, chat: dict, user: dict, text: str) -> str:
        p = d.get("pairing")
        fails = d["fails"].get(str(chat["id"]), 0)
        code = text.split(maxsplit=1)[1].strip().upper() if len(text.split()) > 1 else ""
        g = d.get("pair_global") if isinstance(d.get("pair_global"), dict) else {"n": 0, "t": 0}
        ahora = self.clock()
        if not g.get("t") or ahora - g["t"] > PAIR_TTL:             # ventana nueva
            g = {"n": 0, "t": round(ahora, 3)}
        d["pair_global"] = g
        if g["n"] >= MAX_PAIR_FAILS_GLOBAL:
            return "pair_failed"                                    # bloqueo global: ni se compara el código
        if fails >= MAX_PAIR_FAILS or not p or ahora > p["expires_at"] or not secrets.compare_digest(code, p["code"]):
            g["n"] += 1
            if str(chat["id"]) not in d["fails"] and len(d["fails"]) >= MAX_FAIL_CHATS:
                d["fails"].pop(next(iter(d["fails"])))              # el registro no crece sin límite
            d["fails"][str(chat["id"])] = fails + 1
            return "pair_failed"
        if chat.get("type") not in ("private", "group", "supergroup"):
            return "pair_failed"
        if len(d["paired"]) >= MAX_PAIRED and not any(x["chat_id"] == chat["id"] and x["user_id"] == user["id"] for x in d["paired"]):
            return "pair_failed"
        d["pairing"] = None                                         # un solo uso
        d["paired"] = [x for x in d["paired"] if not (x["chat_id"] == chat["id"] and x["user_id"] == user["id"])]
        d["paired"].append({"chat_id": chat["id"], "user_id": user["id"], "type": chat.get("type"),
                            "name": str(user.get("username") or user.get("first_name") or "")[:60], "paired_at": round(self.clock(), 3)})
        d["tasks"].append({"id": f"pair:{chat['id']}:{user['id']}:{int(self.clock())}", "chat_id": chat["id"], "state": "done",
                           "ts": round(self.clock(), 3), "reply": PAIRED_REPLY, "delivery_attempts": 0, "system": True})
        return "paired"

    # ── ejecución (una vez) y entrega (con reintentos, sin re-ejecutar) ──────────────────────────
    def task_spec(self, t: dict) -> dict:
        d = self.load()
        return {"id": "tg-" + re.sub(r"\W", "_", t["id"]), "tools": "read" if d["permissions"]["files"] else "none",
                "prompt": t["text"], "channel": "telegram"}

    async def execute_pending(self) -> int:
        n = 0
        while True:
            with self._lock:
                d = self.load()
                t = next((x for x in d["tasks"] if x["state"] == "queued"), None)
                if t is None:
                    return n
                t["state"] = "running"                              # marcado ANTES: un reinicio no la repite
                self.save(d)
            try:
                if self.executor is None:
                    raise RuntimeError("sin ejecutor")
                reply, state, err = str(await self.executor(self.task_spec(t)))[:MAX_TEXT], "done", None
            except Exception as exc:                                # noqa: BLE001
                reply, state, err = "No se pudo completar la tarea.", "failed", type(exc).__name__
            with self._lock:
                d = self.load()
                for x in d["tasks"]:
                    if x["id"] == t["id"]:
                        x.update({"state": state, "reply": reply, "error": err})
                self.save(d)
            n += 1

    async def deliver_pending(self, max_attempts: int = 5) -> int:
        enviados = 0
        d = self.load()
        for t in d["tasks"]:
            if t.get("state") not in ("done", "failed", "rejected") or t.get("delivered") or t.get("delivery_attempts", 0) >= max_attempts:
                continue
            texto = t.get("reply") or ("Adjuntos desactivados." if t.get("state") == "rejected" else "")
            if not texto:
                continue
            try:
                await self.call("sendMessage", {"chat_id": t["chat_id"], "text": texto})
                ok = True
            except ChannelError:
                ok = False
            with self._lock:
                d2 = self.load()
                for x in d2["tasks"]:
                    if x["id"] == t["id"]:
                        x["delivery_attempts"] = x.get("delivery_attempts", 0) + 1
                        x["delivered"] = ok
                self.save(d2)
            enviados += int(ok)
        return enviados

    async def poll_once(self, timeout: int = 20) -> dict:
        d = self.load()
        if not d["enabled"] or not d["ref"]:
            return {"skipped": True}
        r = await self.call("getUpdates", {"offset": d["last_update_id"] + 1, "timeout": timeout,
                                           "allowed_updates": json.dumps(["message"])})
        if not isinstance(r, dict) or not r.get("ok") or not isinstance(r.get("result"), list):
            raise ChannelError("err.tg_malformed")
        res = [self.ingest(u) for u in r["result"] if isinstance(u, dict)]
        ejecutadas = await self.execute_pending()
        entregadas = await self.deliver_pending()
        return {"received": len(res), "results": res, "executed": ejecutadas, "delivered": entregadas}

    def recover(self) -> None:
        """Tras reiniciar: lo que quedó `running` NO se repite (resultado desconocido); se avisa al chat."""
        with self._lock:
            d = self.load()
            for t in d["tasks"]:
                if t.get("state") == "running":
                    t.update({"state": "failed", "error": "interrupted", "reply": "La tarea se interrumpió; no se ha repetido."})
            self.save(d)


def channel(data_dir: Path | str | None = None, **kw) -> TelegramChannel:
    if data_dir is None:
        from app.platform_support import paths as _paths
        data_dir = _paths.data_dir()
    return TelegramChannel(data_dir, **kw)


def make_executor(app):
    """Mismo harness que las tareas desatendidas (routes/schedules.build_runner): sin terminal, sin red, sin conectores, sin
    memoria; con `files` solo lectura del proyecto."""
    from app.control_plane.schedules import build_runner
    runner = build_runner(app)

    async def ex(task: dict) -> str:
        return await runner({**task, "prompt": "[Mensaje recibido por Telegram de un usuario emparejado]\n" + task["prompt"]})
    return ex


async def loop(app, interval: float = 2.0) -> None:
    import asyncio
    ch = channel(executor=make_executor(app))
    ch.recover()
    while True:
        try:
            r = await ch.poll_once()
            if r.get("skipped"):
                await asyncio.sleep(30)
        except asyncio.CancelledError:
            raise
        except Exception:                                           # noqa: BLE001 — red caída: se reintenta más tarde
            await asyncio.sleep(30)
        await asyncio.sleep(interval)
