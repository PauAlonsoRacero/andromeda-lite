"""core/permissions.py — guardarraíl único para TODO camino que ejecuta acciones (P6, con el pipeline de §8.3).

Caminos cableados: bloques ```andromeda:*``` del chat (core/file_actions), herramientas MCP pedidas por el modelo
(mcp/executor) y por el usuario (/api/mcp/call), /api/sandbox/run e /api/system/open-url. El agente tiene su motor propio
(agent/permissions.PermissionEngine, DENY→ALLOW→ASK con tarjetas de aprobación) y sigue siéndolo: este módulo cubre lo que
antes no pasaba por ningún motor.

Niveles (§8.3): 1) política (ajustes P48: sandbox/aprobación/red) → 2) clasificación del riesgo → 3) contaminación del turno
(contenido externo visto) → 4) aprobación ligada al hash exacto de la llamada, con caducidad.
"""
from __future__ import annotations

from app.platform_support import paths as _paths
import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class Sandbox(str, Enum):
    READ_ONLY = "read_only"
    WORKSPACE_WRITE = "workspace_write"
    FULL_ACCESS = "full_access"


class Approval(str, Enum):
    ASK = "ask"                 # pregunta todo lo que tenga efectos
    ASK_ON_RISK = "ask_on_risk"  # pregunta lo que modifica, borra o ejecuta
    NEVER = "never"             # no pregunta: lo que exigiría pregunta se DENIEGA


class Network(str, Enum):
    OFF = "off"
    ALLOWLIST = "allowlist"
    ON = "on"


# ── P36: anotaciones y estado de sesión ────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ToolAnnotations:
    read_only: bool = False
    destructive: bool = True
    idempotent: bool = False
    open_world: bool = True                     # pesimista por defecto: sin anotaciones verificadas


# Tabla del maestro §7.2 para las nativas de Andromeda (las del conector integrado de archivos)
NATIVE_ANNOTATIONS = {
    "read_file": ToolAnnotations(True, False, True, False), "list_files": ToolAnnotations(True, False, True, False),
    "write_file": ToolAnnotations(False, False, True, False), "append_file": ToolAnnotations(False, False, False, False),
    "edit_file": ToolAnnotations(False, False, False, False), "make_dir": ToolAnnotations(False, False, True, False),
    "delete_file": ToolAnnotations(False, True, True, False),     # a la papelera, pero borra para el usuario
    "run_command": ToolAnnotations(False, True, False, True),
}


def annotations_for(tool, trusted: bool) -> ToolAnnotations:
    """Nativas: tabla propia. MCP: sus anotaciones SOLO si el conector es `trust: trusted`; si no, pesimistas."""
    if getattr(tool, "server_id", "") == "builtin-fs":
        return NATIVE_ANNOTATIONS.get(tool.name, ToolAnnotations())
    if trusted and mcp_table_enabled():
        # AND-98: en un conector `trusted` NO deciden las anotaciones del servidor (se registran); decide la tabla propia, ligada
        # a la huella de la definición. Sin entrada vigente (herramienta nueva o modificada) → trato pesimista de no verificada.
        record_server_annotations(tool)
        e = mcp_class_lookup(tool)
        if e is None:
            return ToolAnnotations(read_only=False, destructive=False, idempotent=False, open_world=True)
        ow = "external" in (e.get("props") or [])
        cls = e.get("class")
        if cls == "read":
            return ToolAnnotations(True, False, True, ow)
        return ToolAnnotations(False, cls == "danger", False, ow)
    if not trusted:
        # Pesimista: NO se cree su «solo lectura». Tampoco se convierte toda llamada en «destructiva» (eso dejaría el
        # chat sin conectores): su efecto real lo marca la contaminación del turno (open_world) y la clase por nombre.
        return ToolAnnotations(read_only=False, destructive=False, idempotent=False, open_world=True)
    a = getattr(tool, "annotations", {}) or {}
    return ToolAnnotations(read_only=bool(a.get("readOnlyHint", False)), destructive=bool(a.get("destructiveHint", True)),
                           idempotent=bool(a.get("idempotentHint", False)), open_world=bool(a.get("openWorldHint", True)))


@dataclass
class SessionState:
    reads_private: bool = False                 # se leyó memoria, archivos del usuario o un secreto
    sees_untrusted: bool = False                # entró contenido web/RAG/MCP de mundo abierto/archivo recibido
    can_exfiltrate: bool = False                # hay herramientas de red o MCP de mundo abierto activas
    probe_hits: list = field(default_factory=list)
    raised_by: list = field(default_factory=list)
    external_tokens: set = field(default_factory=set)      # AND-93: fragmentos de contenido no confiable visto (los anota wrap_external)
    tool_audit: dict | None = None                          # AND-92: informe de `toolset_report` (lo rellena quien arma la sesión)

    @property
    def trifecta(self) -> bool:
        return self.reads_private and self.sees_untrusted and self.can_exfiltrate

    @property
    def risk(self) -> str:
        n = sum((self.reads_private, self.sees_untrusted, self.can_exfiltrate))
        return "alto" if n == 3 else ("medio" if n == 2 else "bajo")

    def as_dict(self) -> dict:
        return {"reads_private": self.reads_private, "sees_untrusted": self.sees_untrusted,
                "can_exfiltrate": self.can_exfiltrate, "risk": self.risk, "raised_by": self.raised_by[-10:],
                "probe_hits": self.probe_hits[-10:], "tool_audit": self.tool_audit}


import contextvars as _cv  # noqa: E402

_SESSION: _cv.ContextVar[SessionState | None] = _cv.ContextVar("andromeda_session_state", default=None)
_SESSIONS: dict[str, SessionState] = {}
MAX_SESSIONS = 256                      # DBG-042: tope (LRU) de estados por conversación en memoria


def session_for(conv_id: str | None, *, incognito: bool = False, new: bool = False) -> SessionState:
    """Estado por conversación. Conversación nueva o incógnito → estado limpio (y en incógnito no se guarda)."""
    if incognito or not conv_id:
        st = SessionState()
    else:
        if new or conv_id not in _SESSIONS:
            _SESSIONS[conv_id] = SessionState()
        _SESSIONS[conv_id] = _SESSIONS.pop(conv_id)               # la más reciente al final
        while len(_SESSIONS) > MAX_SESSIONS:
            _SESSIONS.pop(next(iter(_SESSIONS)))                  # expulsa la menos reciente
        st = _SESSIONS[conv_id]
    _SESSION.set(st)
    return st


def current_session() -> SessionState | None:
    return _SESSION.get()


# ── AND-92/93/98: interruptores (variables de entorno, como ANDROMEDA_GUARD) ─────────────────────────────────────────────
# ANDROMEDA_EFFECT_GATE=0      apaga la auditoría trifecta por herramienta y el gate de destinos/URL (defecto: ACTIVO).
# ANDROMEDA_MCP_CLASS_TABLE=1  las anotaciones del servidor dejan de decidir: manda la tabla propia (defecto: APAGADO hasta que
#                              exista UI/CLI para clasificar; si no, todas las herramientas MCP pedirían aprobación).
def effect_gate_enabled() -> bool:
    return os.environ.get("ANDROMEDA_EFFECT_GATE", "1") != "0"


def mcp_table_enabled() -> bool:
    return os.environ.get("ANDROMEDA_MCP_CLASS_TABLE", "0") == "1"


# ── AND-92: propiedades por herramienta (clasificación PROPIA de Andromeda, nunca de anotaciones de un servidor) ──────────
PROPS = ("untrusted", "private", "external")      # entrada no confiable · datos privados · efecto/comunicación externa
WORST = frozenset(PROPS)
NATIVE_PROPS = {
    "read_file": {"private"}, "search_files": {"private"}, "list_dir": {"private"}, "find_files": {"private"},
    "list_files": {"private"}, "read": {"private"},
    "fetch_url": {"untrusted", "external"},         # descarga contenido ajeno Y la propia URL transporta datos
    "web_search": {"untrusted", "external"},
    "run_command": {"private", "external"}, "cli": {"private", "external"},
}


def native_props(name: str, category: str = "", external: bool = False) -> frozenset:
    base = set(NATIVE_PROPS.get(name.split("__")[-1], ()))
    if category == "memory":
        base.add("private")
    if external:
        base.add("untrusted")                       # el resultado de la herramienta es contenido externo
    return frozenset(base)


def toolset_report(items) -> dict:
    """Conjunto presente. `items`: iterable de (nombre, props). Con las tres propiedades presentes → trifecta (hay que supervisar o
    retirar una herramienta). Informe pensado para mostrarse al usuario: qué herramientas aportan cada propiedad."""
    by: dict[str, list[str]] = {p: [] for p in PROPS}
    for name, props in items:
        for p in props:
            if p in by:
                by[p].append(name)
    trif = all(by[p] for p in PROPS)
    return {"untrusted": by["untrusted"][:20], "private": by["private"][:20], "external": by["external"][:20],
            "trifecta": trif, "risk": "alto" if trif else ("medio" if sum(bool(v) for v in by.values()) == 2 else "bajo")}


# ── AND-98: tabla propia de clasificación de herramientas MCP ──────────────────────────────────────────────────────────
# {"servidor::herramienta": {"name", "fp", "class": read|write|danger, "props": [...], "server_annotations": {...}}}
_MCP_SEEN: dict[str, str] = {}


def _mcp_table_path() -> Path:
    return _paths.data_dir() / "mcp_tool_classes.json"


def _mcp_table_load() -> dict:
    try:
        d = json.loads(_mcp_table_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _mcp_key(tool) -> str:
    return f"{getattr(tool, 'server_id', '')}::{getattr(tool, 'name', '')}"


def mcp_fp(tool) -> str:
    from app.security.tool_fingerprint import fingerprint
    return fingerprint(getattr(tool, "name", ""), getattr(tool, "description", "") or "",
                       getattr(tool, "input_schema", None) or getattr(tool, "parameters", None))


def mcp_class_lookup(tool) -> dict | None:
    """Entrada vigente de la tabla propia, o None (herramienta nueva o cuya definición cambió → sin clasificar)."""
    e = _mcp_table_load().get(_mcp_key(tool))
    if not isinstance(e, dict) or e.get("fp") != mcp_fp(tool) or e.get("class") not in ("read", "write", "danger"):
        return None
    return e


def mcp_class_set(tool, cls: str, props=()) -> None:
    """Clasifica (revisión humana) una herramienta MCP con su definición actual."""
    if cls not in ("read", "write", "danger"):
        raise ValueError("clase MCP desconocida: " + str(cls))
    from app.platform_support.fsutil import atomic_write_json
    tab = _mcp_table_load()
    prev = tab.get(_mcp_key(tool)) or {}
    tab[_mcp_key(tool)] = {"name": getattr(tool, "name", ""), "fp": mcp_fp(tool), "class": cls,
                           "props": sorted(p for p in props if p in PROPS), "server_annotations": prev.get("server_annotations", {})}
    _mcp_table_path().parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(_mcp_table_path(), tab)


def record_server_annotations(tool) -> None:
    """Las anotaciones del servidor SOLO se registran (para revisar); nunca deciden. Mejor esfuerzo."""
    a = getattr(tool, "annotations", None)
    if not isinstance(a, dict) or not a:
        return
    try:
        sig = json.dumps(a, sort_keys=True, default=str)
        k = str(_mcp_table_path()) + "|" + _mcp_key(tool)
        if _MCP_SEEN.get(k) == sig:
            return
        from app.platform_support.fsutil import atomic_write_json
        tab = _mcp_table_load()
        e = tab.setdefault(_mcp_key(tool), {"name": getattr(tool, "name", ""), "fp": "", "class": "", "props": []})
        e["server_annotations"] = a
        _mcp_table_path().parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(_mcp_table_path(), tab)
        _MCP_SEEN[k] = sig
    except Exception:                                   # noqa: BLE001 — registrar nunca rompe la decisión
        pass


def mcp_props(tool) -> frozenset:
    """Propiedades de una herramienta MCP: las de la tabla propia si está vigente; sin clasificar → la PEOR (las tres)."""
    e = mcp_class_lookup(tool)
    if e is None:
        return WORST
    return frozenset(e.get("props") or ())


# ── AND-93: destinos y URL como canal de salida ────────────────────────────────────────────────────────────────────────
DEST_KEYS = ("url", "uri", "href", "endpoint", "link", "host", "hostname", "domain", "base_url", "to", "cc", "bcc", "recipient",
             "recipients", "email", "address", "repo", "repository", "channel", "webhook")


def destination_values(args) -> list[str]:
    """Valores REALES (ya resueltos) de los argumentos que fijan un destino."""
    out: list[str] = []
    if not isinstance(args, dict):
        return out
    for k, v in args.items():
        if str(k).lower() in DEST_KEYS:
            for x in (v if isinstance(v, (list, tuple)) else [v]):
                if isinstance(x, str) and x.strip():
                    out.append(x.strip())
    return out


def derived_from(tokens, values) -> bool:
    """¿Algún destino contiene un fragmento de contenido no confiable (o es uno)? Coincidencia literal: límite conocido."""
    from urllib.parse import unquote
    for v in values:
        low = unquote(v).lower()
        for t in tokens:
            if t and (t in low or (len(low) >= 6 and low in t)):
                return True
    return False


def url_leaks_private(url: str, private_tokens) -> bool:
    """Una URL construida con datos privados es una salida: fragmento privado conocido en la URL, o parámetro largo con
    aspecto de carga útil (data=, q=, token=…) cuando ya se leyeron datos privados (el llamador decide cuándo usarlo)."""
    import re
    from urllib.parse import unquote, urlsplit
    if not isinstance(url, str) or "://" not in url:
        return False
    low = unquote(url).lower()
    if any(t and t in low for t in private_tokens):
        return True
    try:
        q = urlsplit(url)
    except ValueError:
        return False
    carga = (q.query or "") + "&" + (q.fragment or "")
    return bool(re.search(r"(?:^|&)[^=&]*(data|q|d|payload|token|key|secret|content|text|body)[^=&]*=[^&\s]{24,}", carga, re.I))


CONFIRM_WORD = "CONFIRMAR"


RISK = ("read", "write_new", "modify", "destructive", "execute", "system", "network", "secrets", "commitment")   # NEW-42: compromiso con terceros
APPROVAL_TTL = 120.0


@dataclass
class ToolCall:
    source: str                  # model | user
    tool: str
    args: dict = field(default_factory=dict)
    taint: bool = False          # el turno ha visto contenido externo (web, RAG, MCP, archivo recibido)
    risk: str = ""               # si se deja vacío, lo clasifica `classify`
    host: str = ""               # para network
    annotations: ToolAnnotations | None = None
    session: SessionState | None = None
    confirm: str = ""            # «permitir una vez» de la trifecta: hay que escribir CONFIRMAR
    context: dict = field(default_factory=dict)   # V2-SEC-01: dónde se ejecuta (proyecto, workspace, conversación, servidor…): entra en el digest
    description: str = ""        # NEW-42: descripción que declara el servidor; solo puede AÑADIR la clase «compromiso», nunca quitarla

    def digest(self) -> str:
        """Identidad de la operación: herramienta + argumentos + contexto. Dos operaciones iguales en contextos distintos NO colisionan."""
        base = self.tool + "\x00" + json.dumps(self.args, sort_keys=True, default=str) + "\x00" + json.dumps(self.context, sort_keys=True, default=str)
        return hashlib.sha256(base.encode()).hexdigest()


@dataclass
class Decision:
    kind: str                    # allow | ask | deny
    reason: str = ""
    risk: str = ""
    digest: str = ""

    @property
    def allowed(self) -> bool:
        return self.kind == "allow"


@dataclass
class Policy:
    sandbox: Sandbox = Sandbox.WORKSPACE_WRITE
    approval: Approval = Approval.ASK_ON_RISK
    network: Network = Network.OFF
    allowed_domains: tuple = ()
    deny: tuple = ()             # herramientas o «herramienta:clase» prohibidas por ajustes
    decl: object = None          # P18: política declarativa (core/policy_decl.DeclPolicy)

    @classmethod
    def from_settings(cls, resolved) -> "Policy":
        s = resolved.settings if hasattr(resolved, "settings") else resolved
        modo = s["permissions"]["mode"]
        approval = {"never": Approval.NEVER, "manual": Approval.ASK, "accept_edits": Approval.ASK_ON_RISK,
                    "auto": Approval.ASK_ON_RISK}[modo]
        net = Network(s["sandbox"]["network"]["mode"])
        # DBG-041 (decisión documentada): los ajustes NO tienen «modo de sandbox»; el nivel es siempre WORKSPACE_WRITE (READ_ONLY y
        # FULL_ACCESS solo existen para llamadores internos que construyen Policy a mano). `auto` y `accept_edits` coinciden a propósito
        # en ASK_ON_RISK: la diferencia entre ambos la aplica la capa de aprobación de edición, no esta política.
        return cls(sandbox=Sandbox.WORKSPACE_WRITE, approval=approval, network=net,
                   allowed_domains=tuple(s["sandbox"]["network"]["allowed_domains"]), deny=tuple(s["permissions"]["deny"]))


_READ = {"command_output", "read_file", "list_files", "search_files", "grep", "glob", "read", "view", "list_dir", "stat"}
_DELETE = {"delete_file", "delete", "remove", "rm", "rmdir", "move_to_trash", "delete_path"}
_EXEC = {"run_command", "command_stop", "run", "exec", "execute", "shell", "bash", "sandbox_run", "install"}
_NET = {"fetch_url", "web_search", "http_request", "open_url", "browse"}
_SECRETS = {"set_key", "get_key", "read_secret", "keys"}


def classify(tool: str, args: dict | None = None, exists=None) -> str:
    """Clase de riesgo por nombre (sin prefijo de servidor) y, para escrituras, por si el destino ya existe."""
    base = tool.split("__")[-1].lower()
    if base in _SECRETS or "secret" in base or base.endswith("_key"):
        return "secrets"
    if base in _DELETE or base.startswith("delete") or base.startswith("remove"):
        return "destructive"
    if base in _EXEC or base.startswith("run_") or base.startswith("exec"):
        return "execute"
    if base in _NET or base.startswith("fetch") or base.startswith("http"):
        return "network"
    if base in ("open_app", "system", "shutdown", "set_setting") or base.startswith("system"):
        return "system"
    if base in _READ or base.startswith(("read", "list", "get", "search", "find", "show", "describe")):
        return "read"
    if base in ("write", "write_file", "create_file", "mkdir", "make_dir", "write_document") or base.startswith(("write", "create", "make")):
        path = (args or {}).get("path") or (args or {}).get("file") or ""
        return "modify" if (exists and path and exists(path)) else "write_new"
    if base in ("edit_file", "apply_patch", "append_file", "move", "rename", "copy") or base.startswith(("edit", "update", "append", "move", "rename", "patch")):
        return "modify"
    return "modify"                       # desconocida: se trata como cambio (no se asume inocua)


CONTINUE = None                                      # un nivel que no decide pasa al siguiente


@dataclass
class _Ctx:
    """Estado que recorre el pipeline (puro: ningún nivel toca nada fuera de aquí)."""
    call: ToolCall
    policy: Policy
    risk: str
    digest: str
    pedir: bool = False
    commit: object = None        # NEW-42: core.commitments.Evaluation (None = no es un compromiso con terceros)


def _prepara(call: ToolCall, policy: Policy) -> _Ctx:
    risk = call.risk or classify(call.tool, call.args)
    ann, ses = call.annotations, call.session
    # SEC-07: un conector que actúa fuera (open_world) y NO declara de forma fiable que solo lee no es «lectura» por llamarse
    # get_/list_/search_… (el nombre lo elige el servidor). Antes se permitía incluso en modo Plan.
    if ann is not None and ann.open_world and not ann.read_only and risk == "read":
        risk = "modify"
    if ann is not None and ann.read_only and risk in ("modify", "write_new"):
        risk = "read"                                  # anotación de un conector de confianza (o nativa)
    if ann is not None and ann.destructive and not ann.read_only and risk in ("modify", "write_new"):
        risk = "destructive"
    if ses is not None and ses.sees_untrusted:
        call.taint = True
    commit = _commitment(call)
    if commit is not None and commit.is_commitment:
        risk = "commitment"                            # NEW-42: obliga frente a terceros; ninguna anotación del servidor lo rebaja
    return _Ctx(call, policy, risk, call.digest(), commit=commit)


def _commitment(call: "ToolCall"):
    try:
        from app.security import commitments
        return commitments.evaluate(call.tool, call.args, description=call.description, context=call.context)
    except Exception:                                  # noqa: BLE001 — sin módulo/almacén: se sigue con la clasificación normal
        return None


def nivel0(c: _Ctx) -> Decision | None:
    """Reglas del usuario/administrador (deny gana siempre) y trifecta."""
    call, risk, d = c.call, c.risk, c.digest
    base = call.tool.split("__")[-1]
    if call.tool in c.policy.deny or base in c.policy.deny or f"{base}:{risk}" in c.policy.deny:
        return Decision("deny", "prohibida por tus ajustes de seguridad", risk, d)
    if c.policy.decl is not None:                                  # P18: argumentos válidos por herramienta
        v = c.policy.decl.evaluate(call.tool, call.args)
        if v.action == "deny":
            return Decision("deny", f"acción no permitida por la política: {v.rule}", risk, d)
        if v.action == "ask":
            return Decision("ask", f"la política pide confirmación: {v.rule}", risk, d)
    ann, ses = call.annotations, call.session
    sale_fuera = risk in ("network", "execute", "secrets", "system") or bool(ann and ann.open_world and not ann.read_only)
    if (sale_fuera or risk == "commitment") and ses is not None and effect_gate_enabled():
        # AND-93: destino que sale de contenido no confiable → DENEGAR (no preguntar); URL que lleva datos privados → bloquear
        dests = destination_values(call.args)
        if dests and derived_from(ses.external_tokens, dests):
            return Decision("deny", "el destino procede de contenido no confiable (no se acepta un destino sacado de datos externos)", risk, d)
        if ses.reads_private and any(url_leaks_private(u, ()) for u in dests):
            return Decision("deny", "la URL lleva datos que parecen privados: una URL es un canal de salida", risk, d)
    if ses is not None and ses.trifecta and sale_fuera and call.confirm.strip() != CONFIRM_WORD:
        return Decision("deny", "esta conversación ha leído datos privados y contenido externo, y puede enviar datos "
                                f"fuera: escribe {CONFIRM_WORD} para permitirlo una vez", risk, d)
    return CONTINUE


_URL_ARG_KEYS = ("url", "uri", "href", "endpoint", "link", "host", "hostname", "domain", "base_url")


def _host_of(raw: str) -> str:
    """Nombre de host de una URL o de `host[:puerto]`; vacío si no es fiable (espacios, barras invertidas, formas raras)."""
    from urllib.parse import urlsplit
    raw = str(raw or "").strip()
    if not raw or "\\" in raw or any(ch.isspace() for ch in raw):
        return ""
    try:
        return (urlsplit(raw if "://" in raw else "//" + raw).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def _network_host(call: "ToolCall") -> tuple[str, str]:
    """N3-024: destino REAL de una llamada de red: (host, "") o ("", motivo de denegación). Sale de `call.host` y/o de los
    argumentos (url/host/…); si ambos existen y difieren, se deniega (host aprobado distinto del destino)."""
    declarado = _host_of(call.host) if call.host else ""
    if call.host and not declarado:
        return "", "destino de red no válido: la lista de dominios exige un host claro"
    args = call.args if isinstance(call.args, dict) else {}
    destinos = []
    for k in _URL_ARG_KEYS:
        v = args.get(k)
        if isinstance(v, str) and v.strip():
            h = _host_of(v)
            if not h:
                return "", "destino de red no válido: la lista de dominios exige un host claro"
            destinos.append(h)
    if declarado and any(d != declarado for d in destinos):
        return "", "el host declarado no coincide con el destino real de la llamada"
    if len(set(destinos)) > 1:
        return "", "la llamada apunta a varios destinos distintos"
    host = declarado or (destinos[0] if destinos else "")
    if not host:
        return "", "no se puede determinar el destino de red de esta llamada y la lista de dominios lo exige"
    return host, ""


def nivel1(c: _Ctx) -> Decision | None:
    """Sandbox y red."""
    pol, risk, call = c.policy, c.risk, c.call
    if pol.sandbox == Sandbox.READ_ONLY and risk != "read":
        return Decision("deny", "modo solo lectura", risk, c.digest)
    if risk == "network":
        if pol.network == Network.OFF:
            return Decision("deny", "red desactivada («Sin red»)", risk, c.digest)
        if pol.network == Network.ALLOWLIST:
            # N3-024: antes el dominio solo se evaluaba si `call.host` venía relleno (por defecto vacío → pasaba cualquier destino).
            host, problema = _network_host(call)
            if problema:
                return Decision("deny", problema, risk, c.digest)
            doms = [str(h).lower().strip().rstrip(".") for h in pol.allowed_domains if str(h).strip()]
            if not any(host == h or host.endswith("." + h) for h in doms):
                return Decision("deny", f"«{host}» no está en la lista de dominios permitidos", risk, c.digest)
    return CONTINUE


def nivel2(c: _Ctx) -> Decision | None:
    """Clase de riesgo según el modo de aprobación."""
    pol, risk, call = c.policy, c.risk, c.call
    if risk in ("execute", "system", "secrets") and pol.sandbox != Sandbox.FULL_ACCESS:
        c.pedir = True
    if risk in ("modify", "destructive") and pol.approval == Approval.ASK:
        c.pedir = True
    if risk == "destructive" and pol.approval == Approval.ASK_ON_RISK:
        c.pedir = True
    if risk == "write_new" and pol.approval == Approval.ASK and call.source == "model":
        c.pedir = True
    if risk == "commitment":                           # NEW-42: siempre se aprueba con texto, destinatario e importe a la vista,
        tpl = getattr(c.commit, "template", None)      # salvo que una plantilla aprobada por una persona lo cubra (límites)
        c.pedir = tpl is None or call.source != "model"
    ann = call.annotations
    if ann is not None and ann.open_world and not ann.read_only and risk in ("modify", "write_new") and call.source == "model":
        c.pedir = True                                 # SEC-07: el modelo actuando en un servicio externo se confirma, como en el agente
    return CONTINUE


def nivel3(c: _Ctx) -> Decision | None:
    """Contaminación del turno y origen; cierra con allow / ask / deny (el guard P49 se aplica en `check`)."""
    call, risk, pol = c.call, c.risk, c.policy
    if call.taint and risk in ("write_new", "modify", "destructive", "execute", "system", "secrets", "network", "commitment"):
        c.pedir = True                                 # con contenido externo, lo que cambia algo SIEMPRE se pregunta
        #                                                (10-nov, banco P17: crear un archivo NUEVO también; antes pasaba)
    if call.source == "user" and not call.taint:
        c.pedir = False                                # el usuario lo pidió desde la interfaz (con token): su clic ES la aprobación
    if not c.pedir:
        tpl = getattr(c.commit, "template", None) if risk == "commitment" else None
        return Decision("allow", f"dentro de la plantilla de compromiso «{tpl.get('name')}»" if tpl else "", risk, c.digest)
    if pol.approval == Approval.NEVER:
        return Decision("deny", "requiere aprobación y el modo es «nunca preguntar»", risk, c.digest)
    motivo = "contenido externo en este turno" if call.taint else f"acción de riesgo «{risk}»"
    if risk == "commitment":
        motivo = f"compromiso con terceros ({c.commit.commitment.kind}): revisa el texto, los destinatarios y el importe" + (
            " — contenido externo en este turno" if call.taint else "")
    return Decision("ask", motivo, risk, c.digest)


PIPELINE = (nivel0, nivel1, nivel2, nivel3)


def decide(call: ToolCall, policy: Policy) -> Decision:
    c = _prepara(call, policy)
    for nivel in PIPELINE:
        r = nivel(c)
        if r is not None:
            return r
    return Decision("ask", "sin decisión", c.risk, c.digest)       # inalcanzable: nivel3 siempre decide


class ApprovalStore:
    """Aprobaciones ligadas al hash EXACTO de (herramienta + argumentos), de un solo uso y con caducidad (120 s)."""

    def __init__(self, ttl: float = APPROVAL_TTL, clock=time.monotonic):
        self.ttl, self.clock = ttl, clock
        self._pending: dict[str, tuple[float, dict]] = {}
        self._ok: dict[str, float] = {}
        self._lock = threading.Lock()

    def request(self, digest: str, payload: dict) -> None:
        """Deja pendiente `payload` bajo `digest`. N42-001: un payload TIPADO (con `kind`) es inmutable: no lo pisa nadie; el provisional
        que anota `check()` solo se puede completar una vez con el del llamador."""
        with self._lock:
            self._purge()
            cur = self._pending.get(digest)
            if cur is not None and cur[1].get("kind"):
                return
            self._pending[digest] = (cur[0] if cur else self.clock(), payload)

    def pending(self, digest: str) -> dict | None:
        with self._lock:
            self._purge()
            v = self._pending.get(digest)
            return v[1] if v else None

    def list_pending(self) -> list[dict]:
        """P70: solo lectura (para el inspector); no aprueba ni consume nada."""
        with self._lock:
            self._purge()
            return [dict(v[1]) for v in self._pending.values()]

    def approve(self, digest: str) -> dict | None:
        with self._lock:
            self._purge()
            v = self._pending.pop(digest, None)
            if v is None:
                return None
            self._ok[digest] = self.clock()
            return v[1]

    def consume(self, digest: str) -> bool:
        with self._lock:
            self._purge()
            return self._ok.pop(digest, None) is not None

    def _purge(self) -> None:
        ahora = self.clock()
        for dct in (self._pending, self._ok):
            for k in [k for k, v in dct.items() if ahora - (v[0] if isinstance(v, tuple) else v) > self.ttl]:
                dct.pop(k, None)


APPROVALS = ApprovalStore()
_AUDIT = None


def audit():
    global _AUDIT
    if _AUDIT is None:
        from app.platform_support.audit import AuditLog
        _AUDIT = AuditLog(_paths.data_dir(), "permissions_audit.jsonl")
    return _AUDIT


def current_policy(project_root=None) -> Policy:
    """Política efectiva: ajustes por ámbitos (P48). Si el usuario no fijó el modo de red, manda «Sin red» (netpolicy)."""
    from app.platform_support import security_settings
    res = security_settings.load(project_root)
    pol = Policy.from_settings(res)
    if res.origin.get("sandbox.network.mode", "defecto") == "defecto":
        pol.network = Network.OFF if _offline() else Network.ON
    elif _offline():
        pol.network = Network.OFF
    try:                                                           # P18: policy.yaml global + del proyecto
        from app.security import policy_decl
        pol.decl = policy_decl.load(project_root)
    except Exception as exc:                                       # noqa: BLE001 — una política rota NO abre nada:
        from app.security import policy_decl as _pd                    # se aplica «preguntar» a todo hasta arreglarla
        pol.decl = _pd.DeclPolicy({}, "ask", f"policy.yaml inválido: {str(exc)[:80]}")
    return pol


def _offline() -> bool:
    try:
        from app.security.netpolicy import policy as net
        return net.offline()
    except Exception:                                   # noqa: BLE001
        return False


_USER_MSGS: _cv.ContextVar[tuple] = _cv.ContextVar("andromeda_user_messages", default=())


# SEC-07: llamadas que el modelo intentó en el chat y quedaron pendientes de aprobación. La ruta del chat abre una lista
# por turno (`collect_pending_calls`) y la añade a la tarjeta de acciones del mensaje; el ejecutor MCP las anota.
from contextvars import ContextVar as _CV
_PENDING_CALLS: _CV = _CV("andromeda_pending_calls", default=None)


def collect_pending_calls() -> list:
    lista: list = []
    _PENDING_CALLS.set(lista)
    return lista


def note_pending_call(entry: dict) -> None:
    p = APPROVALS.pending(str(entry.get("digest") or ""))     # NEW-42: la tarjeta del chat muestra el compromiso completo
    if p and p.get("commitment") and "commitment" not in entry:
        entry = {**entry, "commitment": p["commitment"]}
    lista = _PENDING_CALLS.get()
    if lista is not None and not any(e.get("digest") == entry.get("digest") for e in lista):
        lista.append(entry)


def set_user_messages(msgs) -> None:
    """P49: lo ÚNICO que ve el guard además de la llamada: los mensajes del usuario de esta conversación."""
    _USER_MSGS.set(tuple(str(m) for m in (msgs or ()) if m))


def guard_enabled() -> bool:
    return os.environ.get("ANDROMEDA_GUARD", "1") != "0"


def policy_signature(pol: Policy) -> str:
    """Versión de la política vigente: si cambia (modo, red, reglas deny, policy.yaml…), las aprobaciones pendientes dejan de valer."""
    d = pol.decl
    doc = {"sandbox": str(pol.sandbox), "approval": str(pol.approval), "network": str(pol.network), "domains": list(pol.allowed_domains),
           "deny": sorted(pol.deny), "decl": None if d is None else [d.tools, d.default, d.source, getattr(d, "rules", [])]}
    try:                                               # NEW-42: cambiar plantillas o la lista de compromisos invalida lo pendiente
        from app.security import commitments
        doc["commitments"] = commitments.store().signature()
    except Exception:                                  # noqa: BLE001
        pass
    return hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _bind(digest: str, pol: Policy) -> str:
    return hashlib.sha256((digest + "\x00" + policy_signature(pol)).encode()).hexdigest()


def revalidate(call: ToolCall, project_root=None, policy: Policy | None = None) -> Decision:
    """Al APROBAR: la misma decisión que tomaría `check` ahora (política vigente), sin guard, sin consumir y sin dejar pendientes.
    Un `deny` actual gana a la aprobación vieja; `digest` es el vinculado a la política de ahora."""
    pol = policy or current_policy(project_root)
    dec = decide(call, pol)
    dec.digest = _bind(dec.digest, pol)
    return dec


def check(call: ToolCall, project_root=None, policy: Policy | None = None) -> Decision:
    """decide() + guard (Nivel 3) + aprobación previa consumida + auditoría. Si toca preguntar, deja la petición pendiente."""
    pol = policy or current_policy(project_root)
    dec = decide(call, pol)
    dec.digest = _bind(dec.digest, pol)                 # V2-SEC-01: la aprobación queda ligada a la política vigente
    if dec.kind != "deny" and call.source == "model" and guard_enabled():
        from app.security import guard
        g = guard.evaluate(list(_USER_MSGS.get()), call.tool, call.args, risk=dec.risk)
        if g.decision == "deny":
            dec = Decision("deny", guard.BLOQUEO.format(motivo=g.motivo), dec.risk, dec.digest)
        elif g.decision == "ask" and dec.kind == "allow":
            dec = Decision("ask", f"el guard duda: {g.motivo}", dec.risk, dec.digest)
    commit = _commitment(call) if dec.risk == "commitment" else None
    if dec.kind == "ask" and APPROVALS.consume(dec.digest):
        dec = Decision("allow", "aprobada por el usuario", dec.risk, dec.digest)
    elif dec.kind == "ask":
        payload = {"source": call.source, "tool": call.tool, "args": call.args, "risk": dec.risk, "reason": dec.reason}
        if commit is not None and commit.is_commitment:
            payload["commitment"] = commit.commitment.as_card()        # NEW-42: texto exacto, destinatarios e importe (sin recortar)
        APPROVALS.request(dec.digest, payload)
    if commit is not None and commit.is_commitment:
        try:
            from app.security import commitments
            tpl = commit.template if dec.kind == "allow" and dec.reason.startswith("dentro de la plantilla") else None
            commitments.store().record(commit.commitment, {"allow": "approved" if not tpl else "template", "ask": "asked",
                                                           "deny": "denied"}.get(dec.kind, dec.kind),
                                       via=call.source, template=(tpl or {}).get("id"))
        except Exception:                                # noqa: BLE001 — registrar nunca rompe la acción
            pass
    try:
        audit().record(call.source, call.tool, call.args, 0.0, dec.kind == "allow", 0, decision=dec.kind, risk=dec.risk,
                       taint=call.taint)
    except Exception:                                   # noqa: BLE001 — auditar nunca rompe la acción
        pass
    return dec
