"""core/commitments.py — NEW-42: compromisos con terceros que esperan aprobación.

Un «compromiso» es una acción que obliga al usuario frente a otra persona o empresa: ENVIAR (correo, mensaje), PUBLICAR, PAGAR o
transferir, RESERVAR, o emitir un PRESUPUESTO/factura/pedido. Se distinguen de lo que solo cambia archivos locales porque no se
pueden deshacer desde Andromeda.

Clasificación (por herramienta o conector, nunca por el texto que escriba el modelo):
  1. Lista manual del usuario (`<datos>/commitments.json` → `tools`): `{"mcp__gmail__send": "send", "mcp__x__get_quote": "quote",
     "mcp__y__post_draft": null}`. Manda sobre todo lo demás, también para marcar como compromiso algo que se llama get_/list_ (el nombre
     lo elige el servidor: no se fía de él).
  2. Lista explícita incluida (`KNOWN`) para conectores conocidos.
  3. Verbos en el NOMBRE de la herramienta (send_, publish_, pay_, book_, quote…). La descripción del servidor, si se pasa, solo puede
     AÑADIR una clase (nunca quitarla): una descripción que diga «solo lectura» no rebaja nada.

Aprobación: la tarjeta muestra el texto exacto, los destinatarios y el importe. La huella (`fingerprint`) cubre herramienta, texto,
destinatarios, importe, moneda y contexto: cambiar cualquiera invalida lo aprobado. Las PLANTILLAS (aprobadas una vez por una persona)
permiten, dentro de límites (clase, herramienta, importe máximo, destinatarios permitidos, contexto), no preguntar cada vez; fuera de
límite se pregunta. Todo compromiso decidido queda en un registro encadenado (`commitments_audit.jsonl`, core/audit) con hashes, sin
el texto en claro.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

KINDS = ("send", "publish", "pay", "book", "quote")
HUMAN_CHANNELS = ("ui", "api")

# Conectores conocidos (nombre base de la herramienta, sin servidor) → clase. Revisado a mano: no sale de anotaciones del servidor.
KNOWN = {
    "send_email": "send", "send_message": "send", "send_mail": "send", "reply_email": "send", "forward_email": "send",
    "post_message": "send", "chat_post_message": "send", "send_sms": "send", "send_dm": "send", "send_draft": "send",
    "create_post": "publish", "publish_post": "publish", "publish": "publish", "tweet": "publish", "create_tweet": "publish",
    "create_release": "publish", "publish_page": "publish",
    "create_payment": "pay", "pay_invoice": "pay", "transfer_funds": "pay", "send_payment": "pay", "create_charge": "pay",
    "create_refund": "pay", "create_transfer": "pay",
    "create_booking": "book", "book_appointment": "book", "reserve": "book", "create_reservation": "book",
    "create_quote": "quote", "send_quote": "quote", "create_invoice": "quote", "send_invoice": "quote", "create_order": "quote",
    "submit_order": "quote", "place_order": "quote",
}
# Nombre de la herramienta (tokens separados por _ o -). Los VERBOS de acción cuentan siempre (get_and_send_invoice es un compromiso);
# los SUSTANTIVOS (email, order, invoice…) solo si la herramienta no empieza por un verbo de lectura (get_email lee, email_customer envía).
# Que algo se llame get_/list_ NO prueba que solo lea: la descripción puede añadir la clase y la lista manual manda.
_ACTION_VERBS = (
    ("pay", ("pay", "charge", "transfer", "refund", "payout", "purchase", "checkout", "pagar", "cobrar")),
    ("quote", ("quote", "invoice", "estimate", "presupuestar", "facturar")),
    ("book", ("book", "reserve", "reservar")),
    ("publish", ("publish", "tweet", "post", "release", "publicar")),
    ("send", ("send", "reply", "forward", "email", "mail", "sms", "dm", "notify", "invite", "enviar", "submit", "place")),
)
_STRONG = {"send", "reply", "forward", "notify", "invite", "submit", "place", "pay", "charge", "transfer", "refund", "payout", "purchase",
           "checkout", "publish", "tweet", "reserve", "enviar", "pagar", "cobrar", "publicar", "reservar"}
_NOUNS = (
    ("pay", ("payment", "payments", "charge", "charges", "transfer", "transfers", "pago")),
    ("quote", ("order", "orders", "invoice", "invoices", "quote", "quotes", "presupuesto", "factura", "pedido")),
    ("book", ("booking", "bookings", "reservation", "reservations", "reserva")),
    ("publish", ("post", "posts", "tweet", "release")),
    ("send", ("email", "emails", "message", "messages", "sms", "mail")),
)
# Descripción del servidor: solo para AÑADIR una clase (pesimista).
_DESC_HINTS = (
    ("pay", r"\b(pay|payment|charge|transfer money|refund|cobr|pag[ao])"),
    ("quote", r"\b(quote|invoice|purchase order|presupuest|factura)"),
    ("book", r"\b(book(s|ing)?|reserv)"),
    ("publish", r"\b(publish|post(s)? (to|on)|tweet|publica)"),
    ("send", r"\b(sends?|reply|forward|e-?mail(s)? to|envía|enviar)\b"),
)
_READ_ONLY_VERBS = {"get", "list", "search", "find", "read", "fetch", "show", "describe", "view", "count", "check", "draft", "preview"}

_TEXT_KEYS = ("body", "text", "content", "message", "html", "markdown", "description", "note", "comment", "caption", "status")
_SUBJECT_KEYS = ("subject", "title", "summary")
_RECIP_KEYS = ("to", "cc", "bcc", "recipient", "recipients", "email", "emails", "phone", "channel", "chat_id", "user", "users",
               "attendees", "customer", "customer_email", "payee", "account", "destination", "iban", "handle")
_AMOUNT_KEYS = ("amount", "total", "price", "value", "importe", "sum", "cost", "unit_amount")
_CURRENCY_KEYS = ("currency", "moneda", "currency_code")


def _base(tool: str) -> str:
    return str(tool or "").split("__")[-1].lower()


def _tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[_\-.\s]+", name.lower()) if t]


@dataclass
class Classification:
    kind: str | None
    source: str = ""            # manual | known | name | description

    def __bool__(self) -> bool:
        return self.kind is not None


def classify(tool: str, description: str = "", manual: dict | None = None) -> Classification:
    """¿Es `tool` un compromiso? La lista manual manda; luego la conocida, el nombre y (solo para añadir) la descripción."""
    manual = manual if manual is not None else {}
    for clave in (tool, _base(tool)):
        if clave in manual:
            k = manual[clave]
            return Classification(k if k in KINDS else None, "manual")
    for patron, k in manual.items():                                  # comodines: «mcp__gmail__*»
        if any(c in patron for c in "*?[") and fnmatch.fnmatch(tool, patron):
            return Classification(k if k in KINDS else None, "manual")
    base = _base(tool)
    if base in KNOWN:
        return Classification(KNOWN[base], "known")
    toks = _tokens(base)
    lee = bool(toks) and toks[0] in _READ_ONLY_VERBS
    prepara = bool(toks) and toks[0] in ("draft", "preview")          # draft_email / preview_payment solo PREPARAN, no salen
    for kind, verbos in _ACTION_VERBS:
        # Tras un verbo de lectura solo cuentan verbos inequívocos (get_email lee un correo; get_and_send_invoice envía).
        cuales = [t for t in toks[1:] if t in verbos and t in _STRONG] if (lee or prepara) else [t for t in toks if t in verbos]
        if prepara and not any(t in ("send", "submit", "publish", "pay", "place") for t in cuales):
            cuales = []
        if cuales:
            return Classification(kind, "name")
    if not lee and not prepara:
        for kind, nombres in _NOUNS:
            if any(t in nombres for t in toks):
                return Classification(kind, "name")
    desc = str(description or "")[:2000].lower()
    for kind, rx in _DESC_HINTS:
        if desc and re.search(rx, desc):
            return Classification(kind, "description")
    return Classification(None, "")


def _flat_str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    return json.dumps(v, ensure_ascii=False, sort_keys=True, default=str)


def _recipients(args: dict) -> list[str]:
    out: list[str] = []

    def add(v):
        if v is None or v == "":
            return
        if isinstance(v, (list, tuple, set)):
            for x in v:
                add(x)
        elif isinstance(v, dict):
            add(v.get("email") or v.get("address") or v.get("id") or v.get("name") or _flat_str(v))
        else:
            for parte in re.split(r"[,;]\s*", str(v)):
                if parte.strip():
                    out.append(parte.strip().lower())
    for k in _RECIP_KEYS:
        if k in args:
            add(args[k])
    return sorted(set(out))


def _amount(args: dict) -> tuple[float | None, str]:
    cur = ""
    for k in _CURRENCY_KEYS:
        if args.get(k):
            cur = str(args[k]).upper()[:8]
    for k in _AMOUNT_KEYS:
        if k in args and args[k] not in (None, ""):
            v = args[k]
            if isinstance(v, dict):
                cur = cur or str(v.get("currency") or "").upper()[:8]
                v = v.get("value", v.get("amount"))
            s = str(v).strip()
            m = re.match(r"^\s*([€$£¥])?\s*(-?[\d.,]+)\s*([A-Za-z€$£]{0,4})\s*$", s)
            if not m:
                return None, cur or "?"                 # importe ilegible: se mostrará tal cual y NUNCA lo cubre una plantilla
            num = m.group(2)
            if "," in num and "." in num:
                num = num.replace(".", "").replace(",", ".") if num.rfind(",") > num.rfind(".") else num.replace(",", "")
            elif "," in num:
                num = num.replace(",", ".")
            try:
                x = float(num)
            except ValueError:
                return None, cur or "?"
            sym = {"€": "EUR", "$": "USD", "£": "GBP", "¥": "JPY"}
            cur = cur or sym.get(m.group(1) or "", "") or sym.get(m.group(3), "") or (m.group(3) or "").upper()
            # Algunas API (Stripe) dan céntimos en «unit_amount»/«amount» enteros: no se adivina; se muestra tal cual.
            return x, cur
    return None, cur


@dataclass
class Commitment:
    tool: str
    kind: str
    text: str
    subject: str
    recipients: list[str]
    amount: float | None
    currency: str
    amount_raw: str
    context: dict = field(default_factory=dict)

    def as_card(self) -> dict:
        return {"tool": self.tool, "kind": self.kind, "text": self.text, "subject": self.subject, "recipients": list(self.recipients),
                "amount": self.amount, "currency": self.currency, "amount_raw": self.amount_raw, "fingerprint": self.fingerprint()}

    def fingerprint(self) -> str:
        doc = [self.tool, self.kind, self.text, self.subject, self.recipients, self.amount, self.currency, self.amount_raw, self.context]
        return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def extract(tool: str, args: dict | None, kind: str, context: dict | None = None) -> Commitment:
    """Lo que se mostrará COMPLETO en la tarjeta: texto exacto, asunto, destinatarios e importe (sin recortar)."""
    a = args if isinstance(args, dict) else {}
    partes = [_flat_str(a[k]) for k in _TEXT_KEYS if k in a and a[k] not in (None, "")]
    subj = next((_flat_str(a[k]) for k in _SUBJECT_KEYS if a.get(k)), "")
    amt, cur = _amount(a)
    raw = next((_flat_str(a[k]) for k in _AMOUNT_KEYS if k in a and a[k] not in (None, "")), "")
    return Commitment(tool, kind, "\n\n".join(partes), subj, _recipients(a), amt, cur, raw, dict(context or {}))


class CommitmentError(Exception):
    pass


def _norm_recip(r: str) -> str:
    return str(r).strip().lower()


def _recip_ok(r: str, allowed: list[str]) -> bool:
    """Destinatario permitido: exacto, comodín («*@empresa.es») o dominio («@empresa.es»)."""
    r = _norm_recip(r)
    for a in allowed:
        a = _norm_recip(a)
        if not a:
            continue
        if a == r or (a.startswith("@") and r.endswith(a)) or (any(c in a for c in "*?[") and fnmatch.fnmatch(r, a)):
            return True
    return False


class CommitmentStore:
    """Lista manual de herramientas, plantillas con límites y registro de decisiones. JSON con escritura atómica (CORE-04)."""

    def __init__(self, data_dir: Path | str, clock=time.time):
        self.dir = Path(data_dir)
        self.path = self.dir / "commitments.json"
        self.clock = clock
        self._lock = threading.Lock()

    # ── persistencia ─────────────────────────────────────────────────────────────────────────────
    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                raise ValueError
        except (OSError, ValueError):
            d = {}
        d.setdefault("tools", {})
        d.setdefault("templates", [])
        return d

    def _save(self, d: dict) -> None:
        from app.platform_support.fsutil import atomic_write_json
        self.dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, d, ensure_ascii=False, indent=1, sort_keys=True)

    def manual(self) -> dict:
        return dict(self._load()["tools"])

    def signature(self) -> str:
        """Versión de la lista y las plantillas: si cambian, las aprobaciones pendientes dejan de valer (core/permissions._bind)."""
        d = self._load()
        return hashlib.sha256(json.dumps([d["tools"], d["templates"]], sort_keys=True, default=str).encode()).hexdigest()[:16]

    def set_tool(self, tool: str, kind: str | None, *, approved_by: str, via: str) -> None:
        if approved_by != "human" or via not in HUMAN_CHANNELS:
            raise CommitmentError("la clasificación manual solo la cambia una persona desde la interfaz")
        if kind is not None and kind not in KINDS:
            raise CommitmentError(f"clase desconocida: {kind}")
        if not re.fullmatch(r"[\w*?.\-\[\]]{1,160}", str(tool or "")):
            raise CommitmentError("nombre de herramienta no válido")
        with self._lock:
            d = self._load()
            d["tools"][str(tool)] = kind
            self._save(d)

    # ── plantillas ───────────────────────────────────────────────────────────────────────────────
    def templates(self) -> list[dict]:
        return list(self._load()["templates"])

    def add_template(self, tpl: dict, *, approved_by: str, via: str) -> dict:
        """Plantilla aprobada UNA vez por una persona: clase, herramientas (comodines), importe máximo, moneda, destinatarios permitidos y
        (opcional) contexto exacto. Sin destinatarios ni importe máximo no tiene sentido como límite: se rechaza."""
        if approved_by != "human" or via not in HUMAN_CHANNELS:
            raise CommitmentError("una plantilla de compromiso solo la aprueba una persona desde la interfaz")
        kind = tpl.get("kind")
        if kind not in KINDS:
            raise CommitmentError("la plantilla necesita una clase válida")
        recips = [_norm_recip(r) for r in (tpl.get("allowed_recipients") or []) if str(r).strip()]
        if not recips:
            raise CommitmentError("la plantilla necesita al menos un destinatario permitido")
        if any(r in ("*", "*@*", "@") for r in recips):
            raise CommitmentError("un destinatario «cualquiera» no es un límite")
        max_amount = tpl.get("max_amount")
        if kind in ("pay", "quote", "book") and max_amount is None:
            raise CommitmentError("las plantillas de pago, presupuesto o reserva necesitan un importe máximo")
        if max_amount is not None:
            try:
                max_amount = float(max_amount)
            except (TypeError, ValueError):
                raise CommitmentError("importe máximo no válido") from None
            if max_amount < 0:
                raise CommitmentError("importe máximo no válido")
        tools = [str(t) for t in (tpl.get("tools") or []) if str(t).strip()] or ["*"]
        item = {"id": uuid.uuid4().hex[:10], "name": str(tpl.get("name") or kind)[:80], "kind": kind, "tools": tools,
                "allowed_recipients": recips, "max_amount": max_amount, "currency": str(tpl.get("currency") or "").upper()[:8],
                "context": dict(tpl.get("context") or {}), "approved_by": "human", "via": via, "approved_at": round(self.clock(), 3)}
        with self._lock:
            d = self._load()
            d["templates"].append(item)
            self._save(d)
        self._audit("template_added", item["id"], {"kind": kind, "tools": tools})
        return item

    def remove_template(self, tid: str) -> bool:
        with self._lock:
            d = self._load()
            n = len(d["templates"])
            d["templates"] = [t for t in d["templates"] if t.get("id") != tid]
            if len(d["templates"]) == n:
                return False
            self._save(d)
        self._audit("template_removed", tid, {})
        return True

    def covering_template(self, c: Commitment) -> dict | None:
        """La plantilla que cubre ESTE compromiso, o None. Un importe ilegible, sin destinatario o con moneda distinta nunca se cubre."""
        if not c.recipients:
            return None
        for t in self.templates():
            if t.get("kind") != c.kind:
                continue
            if not any(fnmatch.fnmatch(c.tool, p) or fnmatch.fnmatch(_base(c.tool), p) for p in t.get("tools") or ["*"]):
                continue
            if not all(_recip_ok(r, t.get("allowed_recipients") or []) for r in c.recipients):
                continue
            mx = t.get("max_amount")
            if mx is not None or c.amount_raw:
                if c.amount is None:
                    continue
                if mx is not None and c.amount > float(mx):
                    continue
                if t.get("currency") and c.currency and c.currency != t["currency"]:
                    continue
                if t.get("currency") and not c.currency:
                    continue
            ctx = t.get("context") or {}
            if ctx and any(c.context.get(k) != v for k, v in ctx.items()):
                continue
            return t
        return None

    # ── registro ─────────────────────────────────────────────────────────────────────────────────
    def _audit(self, event: str, ref: str, extra: dict) -> None:
        try:
            from app.platform_support.audit import AuditLog
            AuditLog(self.dir, "commitments_audit.jsonl").record("commitments", event, {"ref": ref}, 0.0, True, 0, **extra)
        except Exception:                                              # noqa: BLE001 — auditar nunca rompe la acción
            pass

    def record(self, c: Commitment, decision: str, *, via: str = "", template: str | None = None) -> None:
        """Deja constancia de la decisión SIN el texto en claro: huella, clase, número de destinatarios, importe y moneda."""
        self._audit("decision", c.fingerprint(), {"decision": decision, "kind": c.kind, "target_tool": c.tool,
                                                   "recipients_sha256": hashlib.sha256("\n".join(c.recipients).encode()).hexdigest()[:16],
                                                   "n_recipients": len(c.recipients), "amount": c.amount, "currency": c.currency,
                                                   "via": via, "template": template})

    def log(self, limit: int = 200) -> list[dict]:
        p = self.dir / "commitments_audit.jsonl"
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
            fila = {k: e.get(k) for k in ("ts", "decision", "kind", "amount", "currency", "n_recipients", "template", "via")}
            fila["event"], fila["tool"] = e.get("tool"), e.get("target_tool")      # «tool» del registro = evento; la herramienta va aparte
            out.append(fila)
        return out


@dataclass
class Evaluation:
    commitment: Commitment | None
    template: dict | None = None
    source: str = ""

    @property
    def is_commitment(self) -> bool:
        return self.commitment is not None


def store(data_dir: Path | str | None = None) -> CommitmentStore:
    if data_dir is None:
        from app.platform_support import paths as _paths
        data_dir = _paths.data_dir()
    return CommitmentStore(data_dir)


def evaluate(tool: str, args: dict | None, *, description: str = "", context: dict | None = None,
             st: CommitmentStore | None = None) -> Evaluation:
    """Clasifica y, si es compromiso, extrae los datos y busca una plantilla que lo cubra. No decide permisos: eso lo hace el pipeline."""
    try:
        st = st or store()
        manual = st.manual()
    except Exception:                                                  # noqa: BLE001 — sin almacén: se clasifica igual (más estricto)
        st, manual = None, {}
    cl = classify(tool, description, manual)
    if not cl:
        return Evaluation(None)
    c = extract(tool, args, cl.kind, context)
    tpl = st.covering_template(c) if st is not None else None
    return Evaluation(c, tpl, cl.source)
