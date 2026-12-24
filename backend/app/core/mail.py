"""core/mail.py — NEW-16 / NEW-37 / NEW-68: correo IMAP (lectura) + SMTP (envío aprobado) con identidad propia del agente.

Decisión (docs/DECISIONES-maestro-ver4.2.md, 23 nov): conector genérico con la librería estándar (`imaplib`/`smtplib`, sin
dependencias nuevas) y contraseña de aplicación en el almacén de secretos existente (`mcp/secrets_store`). La cuenta se conecta
con el broker de credenciales (`core/credentials.Broker`): el resto del código solo ve la referencia opaca `cred:<id>`.

Identidades (NEW-68):
  · `agent`    → buzón PROPIO del agente (recomendado). El usuario reenvía o comparte con él lo que quiera que vea. Es lo único
                 que ven las herramientas del agente (`agent/mail_tools.py`). Revocar = borrar su contraseña de aplicación y
                 marcar la cuenta revocada en el broker: no toca la cuenta personal.
  · `personal` → la cuenta del usuario: solo la ve la persona desde la interfaz, NUNCA el agente; envío desactivado por defecto.
Cada acción (leer, preparar, enviar, revocar) queda en `mail_audit.jsonl` (registro encadenado, sin cuerpos) con la identidad.

Lectura (mínimo alcance): `EXAMINE` (solo lectura: no marca como leído), `BODY.PEEK[]`, adjuntos solo por nombre/tamaño (no se
descargan). El contenido es DATO NO CONFIABLE: el triaje es local y determinista (urgencia/tipo por cabeceras y palabras),
la sonda de inyección (`core/pi_probe`) solo MARCA, y nada de lo leído dispara una acción.

Envío (NEW-37): siempre aprobado por una persona. `prepare_send` devuelve la tarjeta (de, para, cc, asunto, cuerpo completos) y
una huella (`core/commitments.Commitment.fingerprint`) + vinculación del broker (cuenta+generación, destinatarios, contenido).
`send` exige la misma huella; cambiar destinatario, asunto o cuerpo (o revocar/cambiar la cuenta) la invalida. Antes de hablar
con el servidor el borrador pasa a `sending`; un corte durante el envío deja `unknown` (resultado desconocido): NUNCA se reenvía
solo. `reconcile` busca el Message-ID en la carpeta de enviados para saber si salió.

Red: todo pasa por `netpolicy.guard` (modo «Sin red», lista de salida) y el servidor debe resolver solo a IP públicas (como
`safe_fetch`); TLS siempre (993/465 directos, 143/587 con STARTTLS obligatorio). Límite honesto: imaplib/smtplib conectan por
nombre; entre la comprobación DNS y la conexión un DNS hostil podría cambiar la respuesta (sin fijado de IP aquí).
`ANDROMEDA_MAIL_ALLOW_PRIVATE=1` permite un servidor de la red local (correo de empresa).
"""
from __future__ import annotations

import email
import email.policy
import email.utils
import hashlib
import html as _html
import imaplib
import json
import os
import re
import secrets
import smtplib
import socket
import ssl
import threading
import time
from dataclasses import asdict, dataclass, field
from email.message import EmailMessage
from pathlib import Path

IDENTITIES = ("agent", "personal")
IMAP_PORTS = (993, 143)
SMTP_PORTS = (465, 587)
TIMEOUT = 20.0
APPROVAL_TTL = 15 * 60.0
MAX_BODY = 20_000
MAX_FETCH = 50
SENT_FOLDERS = ("Sent", "INBOX.Sent", "Sent Items", "Sent Messages", "[Gmail]/Sent Mail", "[Gmail]/Enviados", "Enviados")
_HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$", re.I)
_ADDR_RE = re.compile(r"^[^@\s<>\"',;]{1,64}@[^@\s<>\"',;]{1,253}\.[a-z]{2,63}$", re.I)


class MailError(Exception):
    """`key`: clave i18n estable (err.mail_*). El texto nunca lleva secretos."""

    def __init__(self, key: str, detail: str = ""):
        self.key = key
        super().__init__(f"{key}{': ' + detail[:160] if detail else ''}")


@dataclass
class MailAccount:
    id: str
    address: str
    identity: str
    imap_host: str
    imap_port: int
    smtp_host: str
    smtp_port: int
    username: str
    ref: str = ""
    send_enabled: bool = True
    revoked: bool = False
    sent_folder: str = ""
    created_at: float = 0.0

    def public(self) -> dict:
        d = asdict(self)
        d["secret_key"] = None                          # nunca el nombre ni el valor del secreto hacia fuera
        return d


@dataclass
class Draft:
    id: str
    account: str
    to: list[str]
    subject: str
    body: str
    cc: list[str] = field(default_factory=list)
    in_reply_to: str = ""
    author: str = "human"                               # human | agent
    state: str = "draft"                                # draft | sending | sent | unknown | failed
    pending: dict = field(default_factory=dict)         # {fingerprint, binding, at}
    message_id: str = ""
    error: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0


# ── secretos (adaptador sobre el almacén existente; sin respaldo del entorno: revocar = borrar) ─────────────────────────
class _StoreSecrets:
    def get(self, key: str) -> str | None:
        from app.security import secrets_store
        return secrets_store._stored(key)

    def set(self, key: str, value: str) -> None:
        from app.security import secrets_store
        secrets_store.set_key(key, value)

    def delete(self, key: str) -> None:
        from app.security import secrets_store
        try:
            secrets_store.delete_key(key)
        except secrets_store.SecretDeletePending:
            pass                                        # ya no se resuelve localmente; se reintenta al arrancar


def _resolver(host: str) -> list[str]:
    return sorted({i[4][0] for i in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)})


def _default_imap(host: str, port: int, timeout: float):
    ctx = ssl.create_default_context()
    if port == 993:
        return imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=timeout)
    c = imaplib.IMAP4(host, port, timeout=timeout)
    c.starttls(ssl_context=ctx)                         # sin STARTTLS no hay sesión: nunca en claro
    return c


def _default_smtp(host: str, port: int, timeout: float):
    ctx = ssl.create_default_context()
    if port == 465:
        return smtplib.SMTP_SSL(host, port, context=ctx, timeout=timeout)
    c = smtplib.SMTP(host, port, timeout=timeout)
    c.ehlo()
    c.starttls(context=ctx)
    c.ehlo()
    return c


def _addr_list(v) -> list[str]:
    if v is None or v == "":
        return []
    items = v if isinstance(v, (list, tuple)) else re.split(r"[,;]", str(v))
    out = []
    for x in items:
        x = str(x).strip()
        if not x:
            continue
        if "\n" in x or "\r" in x:
            raise MailError("err.mail_bad_address")
        _, a = email.utils.parseaddr(x)
        if not _ADDR_RE.match(a or ""):
            raise MailError("err.mail_bad_address")
        out.append(a.lower())
    return sorted(dict.fromkeys(out))


def _clean_header(v: str, limit: int = 300) -> str:
    v = str(v or "")
    if "\r" in v or "\n" in v:
        raise MailError("err.mail_bad_header")          # inyección de cabeceras
    return v[:limit]


_ABRE_BLOQUE = re.compile(r"<(script|style|head)\b|<!--", re.I)


def _quita_bloques(h: str) -> str:
    """SA5-03: quita <script>/<style>/<head>…</…> y <!--…--> en tiempo LINEAL. Con `.*?` cada apertura sin cierre releía el resto
    del mensaje (N²: un correo de 2 MB con «<script » repetido congelaba el servidor). Si un cierre no existe, tampoco existirá
    para las aperturas siguientes: se deja de buscarlo."""
    out, pos, muertos = [], 0, set()
    while True:
        m = _ABRE_BLOQUE.search(h, pos)
        if not m:
            break
        nombre = (m.group(1) or "!--").lower()
        if nombre in muertos:
            out.append(h[pos:m.end()])
            pos = m.end()
            continue
        cierre = re.compile("-->" if nombre == "!--" else f"</{nombre}>", re.I).search(h, m.end())
        if cierre is None:
            muertos.add(nombre)
            out.append(h[pos:m.end()])
            pos = m.end()
            continue
        out.append(h[pos:m.start()])
        out.append(" ")
        pos = cierre.end()
    out.append(h[pos:])
    return "".join(out)


def _html_to_text(h: str) -> str:
    h = _quita_bloques(h)
    h = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", h)
    h = re.sub(r"<[^<>]+>", " ", h)
    return re.sub(r"[ \t]+", " ", _html.unescape(h)).strip()


# ── triaje local (sin modelo, sin red) ─────────────────────────────────────────────────────────────────────────────────
_URG = re.compile(r"\b(urgent[e]?|urgencia|asap|lo antes posible|hoy mismo|today|deadline|plazo|vence|vencimiento|"
                  r"immediately|inmediat\w*|última hora|final notice|último aviso|dringend|urgence)\b", re.I)
_SEC = re.compile(r"\b(password|contraseña|verification code|código de verificación|2fa|security alert|alerta de seguridad|"
                  r"inicio de sesión|sign-?in|login attempt)\b", re.I)
_BILL = re.compile(r"\b(invoice|factura|receipt|recibo|payment|pago|importe|amount due|cargo|refund|reembolso)\b", re.I)
_CAL = re.compile(r"\b(invitation|invitación|meeting|reunión|calendar|calendario|evento|event)\b", re.I)
_NOREPLY = re.compile(r"(no-?reply|noreply|notifications?|notificaciones|mailer-daemon|alerts?)@", re.I)


def triage(msg: dict) -> dict:
    """Urgencia (high|normal|low) y tipo (security|billing|calendar|newsletter|notification|personal). Determinista y local.
    `suspicious`/`signals`: la sonda de inyección sobre asunto+cuerpo+HTML crudo. Solo informa: nunca produce acciones."""
    from app.security import pi_probe
    subj, body, frm = str(msg.get("subject") or ""), str(msg.get("text") or ""), str(msg.get("from") or "")
    texto = subj + "\n" + body[:4000]
    reasons: list[str] = []
    if msg.get("ics") or _CAL.search(subj):
        kind = "calendar"
    elif _SEC.search(texto):
        kind = "security"
    elif _BILL.search(texto):
        kind = "billing"
    elif msg.get("list_unsubscribe"):
        kind = "newsletter"
    elif _NOREPLY.search(frm):
        kind = "notification"
    else:
        kind = "personal"
    reasons.append(f"kind:{kind}")
    if _URG.search(subj) or (kind in ("security", "billing") and _URG.search(body[:2000])):
        urgency = "high"
        reasons.append("urgent_words")
    elif kind in ("newsletter", "notification"):
        urgency = "low"
    else:
        urgency = "normal"
    señales = pi_probe.scan(texto + "\n" + str(msg.get("raw_html") or "")[:20000])
    fuertes = [s for s in señales if s not in pi_probe._DEBILES]
    sospechoso = bool(fuertes) or len(señales) >= 2
    if sospechoso:
        reasons.append("injection_suspect")
    snippet = re.sub(r"\s+", " ", body).strip()[:240]
    return {"urgency": urgency, "kind": kind, "reasons": reasons, "suspicious": sospechoso, "signals": señales,
            "summary": snippet}


def parse_message(raw: bytes, uid: str) -> dict:
    m = email.message_from_bytes(raw, policy=email.policy.default)
    texto, raw_html, adj, ics = "", "", [], False
    try:
        cuerpo = m.get_body(preferencelist=("plain", "html"))
    except Exception:                                           # noqa: BLE001
        cuerpo = None
    if cuerpo is not None:
        try:
            contenido = cuerpo.get_content()
        except Exception:                                       # noqa: BLE001 — codificación rota: se lee lo que se pueda
            contenido = (cuerpo.get_payload(decode=True) or b"").decode("utf-8", "replace")
        if cuerpo.get_content_subtype() == "html":
            raw_html, texto = contenido, _html_to_text(contenido)
        else:
            texto = contenido
    for part in m.walk():
        if part.is_multipart():
            continue
        if part.get_content_type() == "text/calendar":
            ics = True
        fn = part.get_filename()
        if fn or part.get_content_disposition() == "attachment":
            nombre = re.sub(r"[\x00-\x1f/\\]", "_", str(fn or "adjunto"))[:120]
            adj.append({"name": nombre, "type": part.get_content_type(), "size": len(part.get_payload(decode=True) or b"")})
    if not raw_html:
        h = next((p for p in m.walk() if p.get_content_type() == "text/html"), None)
        if h is not None:
            try:
                raw_html = h.get_content()
            except Exception:                                   # noqa: BLE001
                raw_html = ""
    frm = str(m.get("From") or "")
    msg = {"uid": uid, "message_id": str(m.get("Message-ID") or "")[:300], "from": email.utils.parseaddr(frm)[1].lower(),
           "from_name": email.utils.parseaddr(frm)[0][:120], "to": [a.lower() for _, a in email.utils.getaddresses([str(m.get("To") or "")]) if a],
           "subject": str(m.get("Subject") or "")[:300], "date": str(m.get("Date") or "")[:80], "text": texto[:MAX_BODY],
           "attachments": adj[:20], "list_unsubscribe": bool(m.get("List-Unsubscribe")), "ics": ics,
           "reply_to": email.utils.parseaddr(str(m.get("Reply-To") or ""))[1].lower()}
    msg["raw_html"] = raw_html[:20000]
    msg["triage"] = triage(msg)
    msg.pop("raw_html")
    return msg


# ── servicio ──────────────────────────────────────────────────────────────────────────────────────────────────────────
class MailService:
    def __init__(self, data_dir: Path | str, *, imap_factory=None, smtp_factory=None, resolver=None, secrets_backend=None,
                 clock=time.time):
        self.dir = Path(data_dir)
        self.mdir = self.dir / "mail"
        self._imap_factory = imap_factory or _default_imap
        self._smtp_factory = smtp_factory or _default_smtp
        self._resolve = resolver or _resolver
        self._secrets = secrets_backend or _StoreSecrets()
        self.clock = clock
        self._lock = threading.RLock()
        from app.security.credentials import Broker
        self.broker = Broker(self.dir / "credential_accounts.json", getter=self._secrets.get, clock=clock)

    # ── persistencia ─────────────────────────────────────────────────────────────────────────────
    def _load(self, name: str, default):
        try:
            d = json.loads((self.mdir / name).read_text(encoding="utf-8"))
            return d if isinstance(d, type(default)) else default
        except (OSError, ValueError):
            return default

    def _save(self, name: str, obj) -> None:
        from app.platform_support.fsutil import atomic_write_json
        self.mdir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.mdir / name, obj, ensure_ascii=False, indent=1)

    def accounts(self) -> list[MailAccount]:
        return [MailAccount(**a) for a in self._load("accounts.json", [])]

    def _save_accounts(self, accs: list[MailAccount]) -> None:
        self._save("accounts.json", [asdict(a) for a in accs])

    def account(self, acc_id: str) -> MailAccount:
        a = next((a for a in self.accounts() if a.id == acc_id), None)
        if a is None:
            raise MailError("err.mail_no_account")
        return a

    def drafts(self) -> list[Draft]:
        return [Draft(**d) for d in self._load("drafts.json", [])]

    def _save_drafts(self, ds: list[Draft]) -> None:
        self._save("drafts.json", [asdict(d) for d in ds])

    def draft(self, did: str) -> Draft:
        d = next((d for d in self.drafts() if d.id == did), None)
        if d is None:
            raise MailError("err.mail_no_draft")
        return d

    def _put_draft(self, d: Draft) -> None:
        with self._lock:
            ds = [x for x in self.drafts() if x.id != d.id] + [d]
            self._save_drafts(ds)

    # ── auditoría con identidad ──────────────────────────────────────────────────────────────────
    def _audit(self, acc: MailAccount | None, action: str, *, actor: str, ok: bool = True, **extra) -> None:
        try:
            from app.platform_support.audit import AuditLog
            AuditLog(self.dir, "mail_audit.jsonl").record(
                "mail", action, {"account": acc.id if acc else "", **{k: v for k, v in extra.items() if k != "outcome"}}, 0.0, ok, 0,
                identity=(acc.address if acc else ""), identity_kind=(acc.identity if acc else ""), actor=actor, **extra)
        except Exception:                                       # noqa: BLE001 — auditar nunca rompe la acción
            pass

    def audit_log(self, limit: int = 100) -> list[dict]:
        p = self.dir / "mail_audit.jsonl"
        try:
            lineas = p.read_text(encoding="utf-8").splitlines()[-max(1, min(int(limit), 1000)):]
        except OSError:
            return []
        out = []
        for l in lineas:
            try:
                e = json.loads(l)
            except ValueError:
                continue
            out.append({k: e.get(k) for k in ("ts", "tool", "identity", "identity_kind", "actor", "ok", "outcome", "n_recipients",
                                               "draft", "message_count")})
        return out[::-1]

    # ── red ──────────────────────────────────────────────────────────────────────────────────────
    def _check_host(self, host: str, port: int, purpose: str, ports: tuple) -> None:
        host = str(host or "").strip().lower().rstrip(".")
        if not _HOST_RE.match(host):
            raise MailError("err.mail_bad_host")
        if int(port) not in ports:
            raise MailError("err.mail_bad_port")
        from app.security.netpolicy import OfflineError, policy
        try:
            policy.guard(purpose, f"https://{host}:{port}")
        except OfflineError as exc:
            raise MailError("err.offline_mode", str(exc)) from None
        if os.environ.get("ANDROMEDA_MAIL_ALLOW_PRIVATE") == "1":
            return
        try:
            ips = self._resolve(host)
        except OSError:
            raise MailError("err.mail_unreachable", "dns") from None
        from app.core.safe_fetch import ip_permitida
        if not ips or not all(ip_permitida(ip) for ip in ips):
            raise MailError("err.mail_private_host")

    def _password(self, acc: MailAccount, *, binding: str | None = None, destination: str = "", content: str = "") -> str:
        from app.security.credentials import CredentialError
        if acc.revoked:
            raise MailError("err.mail_revoked")
        try:
            a = self.broker.get(acc.ref)
            if a.label != acc.address:                          # la referencia apunta a otra cuenta: no se usa
                raise MailError("err.mail_account_mismatch")
            return self.broker.resolve(acc.ref, decision="allow", binding=binding, destination=destination, content=content)
        except CredentialError as exc:
            raise MailError({"revoked": "err.mail_revoked", "expired": "err.mail_expired", "binding": "err.mail_approval_stale",
                             "missing": "err.mail_revoked"}.get(exc.code, "err.mail_credential")) from None

    def _imap_session(self, acc: MailAccount):
        self._check_host(acc.imap_host, acc.imap_port, "mail_imap", IMAP_PORTS)
        pwd = self._password(acc)
        try:
            c = self._imap_factory(acc.imap_host, acc.imap_port, TIMEOUT)
        except (OSError, imaplib.IMAP4.error, ssl.SSLError):
            raise MailError("err.mail_unreachable") from None
        try:
            c.login(acc.username, pwd)
        except imaplib.IMAP4.error:
            self._safe_logout(c)
            raise MailError("err.mail_auth") from None
        except OSError:
            self._safe_logout(c)
            raise MailError("err.mail_unreachable") from None
        return c

    @staticmethod
    def _safe_logout(c) -> None:
        try:
            c.logout()
        except Exception:                                       # noqa: BLE001
            pass

    # ── cuentas ──────────────────────────────────────────────────────────────────────────────────
    def connect(self, cfg: dict, password: str, *, expires_at: float | None = None) -> MailAccount:
        identity = cfg.get("identity") or "agent"
        if identity not in IDENTITIES:
            raise MailError("err.mail_bad_identity")
        address = _addr_list(cfg.get("address"))
        if len(address) != 1:
            raise MailError("err.mail_bad_address")
        if not password or len(password) > 512 or "\n" in password:
            raise MailError("err.mail_bad_password")
        imap_host, smtp_host = str(cfg.get("imap_host") or "").strip().lower(), str(cfg.get("smtp_host") or "").strip().lower()
        try:
            imap_port, smtp_port = int(cfg.get("imap_port") or 993), int(cfg.get("smtp_port") or 465)
        except (TypeError, ValueError):
            raise MailError("err.mail_bad_port") from None
        for h, p, ports in ((imap_host, imap_port, IMAP_PORTS), (smtp_host, smtp_port, SMTP_PORTS)):
            if not _HOST_RE.match(h):
                raise MailError("err.mail_bad_host")
            if p not in ports:
                raise MailError("err.mail_bad_port")
        aid = secrets.token_hex(5)
        key = f"MAIL_{aid.upper()}_APP_PASSWORD"
        self._secrets.set(key, password)
        cuenta = self.broker.connect(f"mail-{identity}", address[0], key, expires_at=expires_at)
        acc = MailAccount(aid, address[0], identity, imap_host, imap_port, smtp_host, smtp_port,
                          _clean_header(cfg.get("username") or address[0], 200), cuenta.ref,
                          send_enabled=(identity == "agent") or bool(cfg.get("send_enabled")),
                          sent_folder=_clean_header(cfg.get("sent_folder") or "", 80), created_at=round(self.clock(), 3))
        with self._lock:
            self._save_accounts(self.accounts() + [acc])
        self._audit(acc, "connect", actor="human")
        return acc

    def set_send_enabled(self, acc_id: str, value: bool) -> MailAccount:
        with self._lock:
            accs = self.accounts()
            a = next((x for x in accs if x.id == acc_id), None)
            if a is None:
                raise MailError("err.mail_no_account")
            a.send_enabled = bool(value)
            self._save_accounts(accs)
        self._invalidate_pending(acc_id)
        self._audit(a, "send_enabled" if value else "send_disabled", actor="human")
        return a

    def revoke(self, acc_id: str) -> MailAccount:
        """Corta el acceso: borra la contraseña de aplicación, revoca la referencia (sube la generación: toda aprobación previa
        deja de valer), borra la caché local de esa cuenta. No toca ninguna otra cuenta."""
        from app.security.credentials import CredentialError
        with self._lock:
            accs = self.accounts()
            a = next((x for x in accs if x.id == acc_id), None)
            if a is None:
                raise MailError("err.mail_no_account")
            try:
                key = self.broker.get(a.ref).key
                self.broker.revoke(a.ref)
                self._secrets.delete(key)
            except CredentialError:
                pass
            a.revoked = True
            self._save_accounts(accs)
            try:
                (self.mdir / f"cache_{acc_id}.json").unlink()
            except OSError:
                pass
        self._invalidate_pending(acc_id)
        self._audit(a, "revoke", actor="human")
        return a

    def remove(self, acc_id: str) -> None:
        a = self.account(acc_id)
        if not a.revoked:
            self.revoke(acc_id)
        with self._lock:
            self._save_accounts([x for x in self.accounts() if x.id != acc_id])
            self._save_drafts([d for d in self.drafts() if d.account != acc_id])

    def _invalidate_pending(self, acc_id: str) -> None:
        with self._lock:
            ds = self.drafts()
            for d in ds:
                if d.account == acc_id and d.pending:
                    d.pending = {}
            self._save_drafts(ds)

    # ── lectura ──────────────────────────────────────────────────────────────────────────────────
    def fetch(self, acc_id: str, *, limit: int = 20, actor: str = "human") -> dict:
        acc = self.account(acc_id)
        if actor == "agent" and acc.identity != "agent":
            raise MailError("err.mail_not_shared")
        limit = max(1, min(int(limit), MAX_FETCH))
        c = self._imap_session(acc)
        msgs, malformadas = [], 0
        try:
            typ, _ = c.select("INBOX", readonly=True)           # EXAMINE: no cambia flags
            if typ != "OK":
                raise MailError("err.mail_malformed", "select")
            typ, data = c.uid("SEARCH", None, "ALL")
            if typ != "OK" or not data or not isinstance(data[0], (bytes, str)):
                raise MailError("err.mail_malformed", "search")
            crudo = data[0].decode("ascii", "replace") if isinstance(data[0], bytes) else data[0]
            uids = crudo.split()
            if any(not u.isdigit() for u in uids):
                raise MailError("err.mail_malformed", "uids")
            for uid in reversed(uids[-limit:]):
                typ, d = c.uid("FETCH", uid, "(BODY.PEEK[])")
                raw = next((p[1] for p in (d or []) if isinstance(p, tuple) and len(p) >= 2 and isinstance(p[1], bytes)), None)
                if typ != "OK" or raw is None:
                    malformadas += 1
                    continue
                try:
                    msgs.append(parse_message(raw, uid))
                except Exception:                               # noqa: BLE001 — un mensaje roto no tumba la bandeja
                    malformadas += 1
        except (imaplib.IMAP4.error, OSError):
            raise MailError("err.mail_unreachable") from None
        finally:
            self._safe_logout(c)
        cache = {"account": acc_id, "fetched_at": round(self.clock(), 3), "messages": msgs, "malformed": malformadas}
        with self._lock:
            if not self.account(acc_id).revoked:                 # revocada mientras se leía: no se guarda nada
                self._save(f"cache_{acc_id}.json", cache)
        self._audit(acc, "fetch", actor=actor, message_count=len(msgs))
        return cache

    def cached(self, acc_id: str, *, actor: str = "human") -> dict:
        acc = self.account(acc_id)
        if actor == "agent" and acc.identity != "agent":
            raise MailError("err.mail_not_shared")
        if acc.revoked:
            raise MailError("err.mail_revoked")
        return self._load(f"cache_{acc_id}.json", {"account": acc_id, "messages": [], "fetched_at": None, "malformed": 0})

    def agent_accounts(self) -> list[MailAccount]:
        return [a for a in self.accounts() if a.identity == "agent" and not a.revoked]

    # ── borradores ───────────────────────────────────────────────────────────────────────────────
    def create_draft(self, acc_id: str, *, to, subject: str, body: str, cc=None, in_reply_to: str = "", author: str = "human") -> Draft:
        acc = self.account(acc_id)
        if acc.revoked:
            raise MailError("err.mail_revoked")
        if author == "agent" and acc.identity != "agent":
            raise MailError("err.mail_not_shared")
        tos, ccs = _addr_list(to), _addr_list(cc)
        if not tos:
            raise MailError("err.mail_bad_address")
        if len(tos) + len(ccs) > 50 or len(str(body or "")) > 100_000:
            raise MailError("err.mail_too_large")
        now = round(self.clock(), 3)
        d = Draft(secrets.token_hex(6), acc_id, tos, _clean_header(subject), str(body or ""), ccs,
                  _clean_header(in_reply_to, 300), "agent" if author == "agent" else "human", created_at=now, updated_at=now)
        self._put_draft(d)
        self._audit(acc, "draft", actor=author, draft=d.id)
        return d

    def reply_draft(self, acc_id: str, uid: str, *, author: str = "human") -> Draft:
        """Borrador de respuesta al remitente (From, no Reply-To: la tarjeta lo enseña igualmente antes de enviar)."""
        cache = self.cached(acc_id, actor=author)
        m = next((x for x in cache.get("messages", []) if str(x.get("uid")) == str(uid)), None)
        if m is None:
            raise MailError("err.mail_no_message")
        subj = m.get("subject") or ""
        subj = subj if subj.lower().startswith(("re:", "re :")) else f"Re: {subj}"
        cita = "\n".join("> " + l for l in str(m.get("text") or "").splitlines()[:40])
        return self.create_draft(acc_id, to=[m["from"]], subject=re.sub(r"[\r\n]+", " ", subj)[:300], body=f"\n\n{cita}",
                                 in_reply_to=re.sub(r"[\r\n]+", " ", m.get("message_id") or ""), author=author)

    def update_draft(self, did: str, fields: dict) -> Draft:
        """Cualquier cambio (destinatario, asunto, cuerpo) anula la aprobación pendiente."""
        with self._lock:
            d = self.draft(did)
            if d.state not in ("draft", "failed"):
                raise MailError("err.mail_bad_state")
            if "to" in fields:
                d.to = _addr_list(fields["to"])
                if not d.to:
                    raise MailError("err.mail_bad_address")
            if "cc" in fields:
                d.cc = _addr_list(fields["cc"])
            if "subject" in fields:
                d.subject = _clean_header(fields["subject"])
            if "body" in fields:
                if len(str(fields["body"] or "")) > 100_000:
                    raise MailError("err.mail_too_large")
                d.body = str(fields["body"] or "")
            d.pending, d.state, d.error, d.updated_at = {}, "draft", "", round(self.clock(), 3)
            self._put_draft(d)
        return d

    def reopen(self, did: str) -> Draft:
        """Un envío con resultado desconocido vuelve a borrador SOLO a petición de la persona (puede haber salido ya)."""
        with self._lock:
            d = self.draft(did)
            if d.state != "unknown":
                raise MailError("err.mail_bad_state")
            d.state, d.pending, d.message_id = "draft", {}, ""
            self._put_draft(d)
        return d

    def delete_draft(self, did: str) -> None:
        with self._lock:
            ds = self.drafts()
            if not any(d.id == did for d in ds):
                raise MailError("err.mail_no_draft")
            self._save_drafts([d for d in ds if d.id != did])

    # ── envío aprobado ───────────────────────────────────────────────────────────────────────────
    def _commitment(self, d: Draft, acc: MailAccount):
        from app.security import commitments
        args = {"to": d.to, "cc": d.cc, "subject": d.subject, "body": d.body}
        gen = self.broker.get(acc.ref).generation
        return commitments.extract("mail__send_email", args, "send",
                                   {"from": acc.address, "account": acc.ref, "identity": acc.identity, "generation": gen,
                                    "in_reply_to": d.in_reply_to})

    @staticmethod
    def _content(d: Draft, acc: MailAccount) -> str:
        return json.dumps([acc.address, d.to, d.cc, d.subject, d.body, d.in_reply_to], ensure_ascii=False)

    def prepare_send(self, did: str) -> dict:
        """Tarjeta de aprobación: de, para, cc, asunto y cuerpo COMPLETOS + huella. No envía nada."""
        with self._lock:
            d = self.draft(did)
            acc = self.account(d.account)
            if acc.revoked:
                raise MailError("err.mail_revoked")
            if not acc.send_enabled:
                raise MailError("err.mail_send_disabled")
            if d.state not in ("draft", "failed"):
                raise MailError("err.mail_bad_state")
            self._password(acc)                                  # revocada/caducada: se dice ahora, no al aprobar
            c = self._commitment(d, acc)
            dest = ",".join(d.to + d.cc)
            d.pending = {"fingerprint": c.fingerprint(), "binding": self.broker.bind(acc.ref, dest, self._content(d, acc)),
                         "at": round(self.clock(), 3)}
            self._put_draft(d)
        self._audit(acc, "prepare_send", actor="human", draft=did, n_recipients=len(d.to) + len(d.cc))
        card = c.as_card()
        card.update({"from": acc.address, "identity": acc.identity, "cc": d.cc, "to": d.to, "subject": d.subject, "body": d.body,
                     "draft": d.id, "author": d.author})
        return card

    def send(self, did: str, fingerprint: str, *, approved_by: str, via: str) -> Draft:
        from app.security import commitments
        if approved_by != "human" or via not in commitments.HUMAN_CHANNELS:
            raise MailError("err.mail_human_only")
        with self._lock:
            d = self.draft(did)
            acc = self.account(d.account)
            if d.state not in ("draft", "failed"):
                raise MailError("err.mail_bad_state")
            pend = d.pending or {}
            c = self._commitment(d, acc) if not acc.revoked else None
            vigente = pend and self.clock() - float(pend.get("at") or 0) <= APPROVAL_TTL
            if c is None or not vigente or not fingerprint or pend.get("fingerprint") != fingerprint or c.fingerprint() != fingerprint:
                d.pending = {}
                self._put_draft(d)
                raise MailError("err.mail_approval_stale")
            if not acc.send_enabled:
                raise MailError("err.mail_send_disabled")
            dest = ",".join(d.to + d.cc)
            pwd = self._password(acc, binding=pend.get("binding"), destination=dest, content=self._content(d, acc))
            self._check_host(acc.smtp_host, acc.smtp_port, "mail_smtp", SMTP_PORTS)
            dominio = acc.address.split("@", 1)[1]
            msg = EmailMessage()
            msg["From"], msg["To"], msg["Subject"] = acc.address, ", ".join(d.to), d.subject
            if d.cc:
                msg["Cc"] = ", ".join(d.cc)
            msg["Date"] = email.utils.formatdate(localtime=True)
            msg["Message-ID"] = email.utils.make_msgid(domain=dominio)
            if d.in_reply_to:
                msg["In-Reply-To"] = msg["References"] = d.in_reply_to
            msg.set_content(d.body)
            d.pending, d.state, d.message_id, d.error = {}, "sending", str(msg["Message-ID"]), ""
            self._put_draft(d)                                   # antes de hablar con el servidor: un corte queda «unknown»
        commitments.store(self.dir).record(c, "approved", via=via)
        fase = "connect"
        try:
            s = self._smtp_factory(acc.smtp_host, acc.smtp_port, TIMEOUT)
            try:
                s.login(acc.username, pwd)
                fase = "data"
                s.send_message(msg, from_addr=acc.address, to_addrs=d.to + d.cc)
            finally:
                try:
                    s.quit()
                except Exception:                               # noqa: BLE001
                    pass
            d.state = "sent"
        except smtplib.SMTPAuthenticationError:
            d.state, d.error = "failed", "err.mail_auth"
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError):
            d.state, d.error = "failed", "err.mail_rejected"
        except (TimeoutError, socket.timeout, smtplib.SMTPServerDisconnected, OSError, smtplib.SMTPException):
            # Antes de DATA no salió nada; durante DATA no se sabe: NUNCA se reintenta solo
            d.state, d.error = ("unknown", "err.mail_unknown_outcome") if fase == "data" else ("failed", "err.mail_unreachable")
        with self._lock:
            self._put_draft(d)
        self._audit(acc, "send", actor="human", ok=d.state == "sent", outcome=d.state, draft=did, n_recipients=len(d.to) + len(d.cc))
        return d

    def reconcile(self, did: str) -> Draft:
        """Tras un resultado desconocido: busca el Message-ID en la carpeta de enviados (solo lectura). Nunca reenvía."""
        d = self.draft(did)
        if d.state != "unknown" or not d.message_id:
            raise MailError("err.mail_bad_state")
        acc = self.account(d.account)
        c = self._imap_session(acc)
        encontrado = False
        try:
            for carpeta in ([acc.sent_folder] if acc.sent_folder else []) + list(SENT_FOLDERS):
                try:
                    typ, _ = c.select(f'"{carpeta}"', readonly=True)
                except imaplib.IMAP4.error:
                    continue
                if typ != "OK":
                    continue
                typ, data = c.uid("SEARCH", None, "HEADER", "Message-ID", d.message_id)
                if typ == "OK" and data and isinstance(data[0], (bytes, str)) and data[0].split():
                    encontrado = True
                    break
        except (imaplib.IMAP4.error, OSError):
            raise MailError("err.mail_unreachable") from None
        finally:
            self._safe_logout(c)
        if encontrado:
            with self._lock:
                d.state, d.error = "sent", ""
                self._put_draft(d)
        self._audit(acc, "reconcile", actor="human", outcome=d.state, draft=did)
        return d


def service(data_dir: Path | str | None = None) -> MailService:
    if data_dir is None:
        from app.platform_support import paths as _paths
        data_dir = _paths.data_dir()
    return MailService(data_dir)


def opt_in_live_config() -> dict | None:
    """Prueba REAL opt-in (no se ejecuta en la batería): ANDROMEDA_MAIL_LIVE=1 + ANDROMEDA_MAIL_LIVE_{ADDRESS,IMAP_HOST,SMTP_HOST,
    USER,PASSWORD,TO}. Ver tests/test_new16_correo.py::test_prueba_real_opt_in."""
    if os.environ.get("ANDROMEDA_MAIL_LIVE") != "1":
        return None
    g = lambda k: os.environ.get(f"ANDROMEDA_MAIL_LIVE_{k}", "")        # noqa: E731
    return {"address": g("ADDRESS"), "imap_host": g("IMAP_HOST"), "smtp_host": g("SMTP_HOST"), "username": g("USER"),
            "password": g("PASSWORD"), "to": g("TO"), "identity": "agent"}


def hash_text(t: str) -> str:
    return hashlib.sha256((t or "").encode()).hexdigest()[:16]
