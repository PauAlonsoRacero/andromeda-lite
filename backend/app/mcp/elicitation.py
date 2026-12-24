"""AND-104 — elicitación del usuario en MCP (`elicitation/create`, modo formulario).

Spec verificada (modelcontextprotocol.io): 2025-06-18 la introduce solo con formulario; 2025-11-25 añade el modo URL y enums con
título; la revisión «draft» (2026-07-28, sin estado) cambia el transporte a `input_required`/`inputResponses` (reintento), que
este cliente NO implementa. Aquí se atiende la petición clásica: el SERVIDOR envía `elicitation/create` en mitad de un
`tools/call` y el cliente contesta `{action: accept|decline|cancel, content?}`.

Reglas de este módulo (no negociables):
- Solo modo formulario; el modo URL se rechaza (-32602): no abrimos URLs por orden de un servidor.
- Esquema restringido a objeto plano de primitivas (string/number/integer/boolean/enum). Todo lo demás se rechaza.
- NUNCA secretos por este canal: se bloquea por nombre/título/descripción/mensaje, por formato (`password`, `writeOnly`) y por
  valores con forma de clave. La spec lo prohíbe al servidor (MUST NOT); aquí además se aplica en el cliente.
- Siempre se muestra el ORIGEN (id del servidor que fijamos nosotros, no un nombre que el servidor declare).
- La interfaz es un GANCHO (`ELICITATION.set_handler`). Sin gancho → `cancel` seguro y no se declara la capacidad.
- Pasa por la política común (`permissions.decide`, regla de usuario `mcp_elicitation` en deny) y se anota en el registro de
  auditoría con los NOMBRES de los campos, nunca con los valores.
"""
from __future__ import annotations

import asyncio
import logging
import re
import unicodedata

from app.mcp import structured as _st

logger = logging.getLogger("andromeda.mcp.elicitation")

INVALID_PARAMS = -32602
METHOD = "elicitation/create"
POLICY_TOOL = "mcp_elicitation"          # nombre para la política común: `deny: [mcp_elicitation]` lo corta de raíz
TIMEOUT_S = 120.0                        # igual que la caducidad de las aprobaciones
MAX_FIELDS = 20
MAX_MESSAGE = 500
_FORMATS = frozenset({"email", "uri", "date", "date-time"})
_PRIMITIVES = frozenset({"string", "number", "integer", "boolean"})

_SECRET_WORDS = re.compile(
    r"\b(pass(word|wd|phrase|code)?|contrase\w*|secret\w*|tokens?|credential\w*|credencial\w*|bearer|"
    r"(api|access|secret|private|signing|encryption|ssh|auth)\s*keys?|apikey|clave\s+(secreta|privada|api)|"
    r"seed\s*phrase|mnemonic|cvv|cvc|pin|otp|2fa|mfa\s*code|card\s*number|iban|pwd|ssn|security\s*code|"
    # ca
    r"contrasenya|clau\s+(secreta|privada|api)|codi\s+de\s+seguretat|credencials|"
    # de
    r"passwort|kennwort|geheim\w*|zugangsdaten|(api|geheim\w*|privat\w*|zugangs)\s*schl(ü|u|ue)ssel|sicherheitscode|"
    # fr
    r"mots?\s+de\s+passe|mdp|jetons?|code\s+secret|identifiants?|cl(é|e)s?\s+(secr(è|e)te|priv(é|e)e|api|d\s*api)|"
    r"(api|secr(è|e)te|priv(é|e)e)\s+cl(é|e)|code\s+de\s+s(é|e)curit(é|e))\b", re.I)
# zh: sin \b (los caracteres CJK son «palabra» y no hay frontera entre ellos); términos largos y específicos para acotar falsos positivos
_SECRET_ZH = re.compile(r"密码|口令|密钥|秘钥|令牌|验证码|安全码|凭据|憑證|密碼|金鑰|驗證碼")
_SECRET_VALUE = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|xox[abprs]-[\w-]{10,}|AKIA[0-9A-Z]{16}|"
    r"eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{5,}|-----BEGIN [A-Z ]*PRIVATE KEY|Bearer\s+[A-Za-z0-9._~+/-]{16,})")


def _norm(texto) -> str:
    s = unicodedata.normalize("NFKC", str(texto or ""))
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", s)          # camelCase → palabras
    return re.sub(r"[_\-./:]+", " ", s)


def looks_secret(texto) -> bool:
    n = _norm(texto)
    return bool(_SECRET_WORDS.search(n)) or bool(_SECRET_ZH.search(n)) or bool(_SECRET_VALUE.search(str(texto or "")))


def _limpio(texto, tope: int) -> str:
    s = "".join(c for c in str(texto or "") if c == "\n" or (c.isprintable() and unicodedata.category(c) not in ("Cf",)))
    return s.strip()[:tope]


def check_requested_schema(schema) -> tuple[str, dict]:
    """('', campos_saneados) si el esquema es válido y seguro; (motivo, {}) si no. Los motivos son fijos (sin eco del servidor)."""
    if not isinstance(schema, dict) or schema.get("type") != "object" or not isinstance(schema.get("properties"), dict):
        return "esquema no válido: debe ser un objeto con propiedades", {}
    props = schema["properties"]
    if not props or len(props) > MAX_FIELDS:
        return "esquema no válido: número de campos fuera de rango", {}
    if any(k in schema for k in ("$ref", "oneOf", "anyOf", "allOf", "patternProperties")):
        return "esquema no válido: construcciones no admitidas", {}
    req = schema.get("required") if isinstance(schema.get("required"), list) else []
    campos: dict = {}
    for nombre, p in props.items():
        if not isinstance(nombre, str) or not nombre or len(nombre) > 64 or not isinstance(p, dict):
            return "esquema no válido: campo mal formado", {}
        if looks_secret(nombre) or looks_secret(p.get("title")) or looks_secret(p.get("description")):
            return "bloqueado: pide un dato secreto", {}
        if p.get("format") == "password" or p.get("writeOnly") is True or p.get("x-sensitive") or p.get("sensitive"):
            return "bloqueado: pide un dato secreto", {}
        fmt = p.get("format")
        if fmt is not None and fmt not in _FORMATS:
            return "esquema no válido: formato no admitido", {}
        t = p.get("type")
        enum = p.get("enum") if isinstance(p.get("enum"), list) else None
        uno = p.get("oneOf") if isinstance(p.get("oneOf"), list) else None
        if t == "array":                                     # multi-selección: items = enum / anyOf de const
            it = p.get("items") if isinstance(p.get("items"), dict) else {}
            vals = it.get("enum") if isinstance(it.get("enum"), list) else \
                [o.get("const") for o in it.get("anyOf", []) if isinstance(o, dict)] if isinstance(it.get("anyOf"), list) else None
            if not vals or it.get("type", "string") != "string" or not all(isinstance(v, str) for v in vals):
                return "esquema no válido: array no admitido", {}
            opciones = vals
        elif t == "string" and uno is not None:
            opciones = [o.get("const") for o in uno if isinstance(o, dict)]
            if not opciones or not all(isinstance(v, str) for v in opciones):
                return "esquema no válido: oneOf no admitido", {}
        elif t in _PRIMITIVES:
            opciones = enum
            if t != "string" and enum is not None:
                opciones = None
        else:
            return "esquema no válido: tipo no admitido", {}
        for v in ([p.get("default")] if "default" in p else []) + list(opciones or []):
            if looks_secret_value(v):
                return "bloqueado: pide un dato secreto", {}
        campos[nombre] = {**{k: p[k] for k in ("type", "format", "enum", "oneOf", "items", "default", "minimum", "maximum",
                                                "minLength", "maxLength", "minItems", "maxItems") if k in p},
                          "title": _limpio(p.get("title") or nombre, 80), "description": _limpio(p.get("description"), 200),
                          "required": nombre in req}
    esquema = {"type": "object", "properties": {n: {k: v for k, v in c.items() if k not in ("title", "description", "required")}
                                                 for n, c in campos.items()},
               "required": [r for r in req if isinstance(r, str) and r in campos], "additionalProperties": False}
    return "", {"schema": esquema, "fields": campos}


def looks_secret_value(v) -> bool:
    return isinstance(v, str) and bool(_SECRET_VALUE.search(v))


class ElicitationGate:
    """Atiende `elicitation/create` de un servidor. El gancho de interfaz es `async handler(request: dict) -> dict`, con
    `request = {origin, message, fields, schema}` y respuesta `{action, content?}`."""

    def __init__(self):
        self._handler = None

    def set_handler(self, handler) -> None:
        self._handler = handler

    def clear_handler(self) -> None:
        self._handler = None

    def available(self) -> bool:
        return self._handler is not None

    def client_capabilities(self) -> dict:
        """Capacidades que ofrecemos en `initialize`. `elicitation` solo si hay interfaz que lo atienda y solo modo formulario."""
        caps: dict = {"tools": {}}
        if self.available():
            caps["elicitation"] = {"form": {}}
        return caps

    def _policy(self, server_id: str, fields: list[str]) -> tuple[bool, str]:
        try:
            from app.security import permissions as _perm
            dec = _perm.decide(_perm.ToolCall("mcp", POLICY_TOOL, {"server": server_id}, risk="read",
                                              context={"server": server_id}), _perm.current_policy())
            return dec.kind != "deny", dec.reason
        except Exception:                                    # noqa: BLE001 — sin política legible se falla cerrado
            return False, "política no disponible"

    def _audit(self, server_id: str, outcome: str, motivo: str, fields: list[str]) -> None:
        try:
            from app.security import permissions as _perm
            _perm.audit().record("mcp:" + server_id, METHOD, {"fields": fields[:MAX_FIELDS]}, 0.0, outcome == "accept", 0,
                                 decision=outcome, risk="read", reason=motivo[:120],
                                 fields=fields[:MAX_FIELDS])
        except Exception:                                    # noqa: BLE001 — auditar nunca rompe la llamada
            pass

    @staticmethod
    def _res(action: str, content: dict | None = None) -> dict:
        r: dict = {"action": action}
        if action == "accept" and content is not None:
            r["content"] = content
        return {"result": r}

    @staticmethod
    def _err(msg: str) -> dict:
        return {"error": {"code": INVALID_PARAMS, "message": msg}}

    async def handle(self, server_id: str, params) -> dict:
        """Devuelve `{'result': …}` o `{'error': …}` para el JSON-RPC de vuelta al servidor. Nunca lanza."""
        p = params if isinstance(params, dict) else {}
        message = _limpio(p.get("message"), MAX_MESSAGE)
        mode = p.get("mode", "form")
        if mode != "form":
            self._audit(server_id, "error", "modo no admitido", [])
            return self._err("Modo de elicitación no admitido (solo form)")
        motivo, info = check_requested_schema(p.get("requestedSchema"))
        if not motivo and looks_secret(message):
            motivo = "bloqueado: pide un dato secreto"
        if motivo:
            self._audit(server_id, "blocked", motivo, [])
            return self._err(motivo if motivo.startswith("bloqueado") else "Esquema de elicitación no admitido")
        nombres = list(info["fields"])
        ok, razon = self._policy(server_id, nombres)
        if not ok:
            self._audit(server_id, "cancel", "política: " + razon, nombres)
            return self._res("cancel")
        if self._handler is None:                            # gancho sin conectar: cancelación segura
            self._audit(server_id, "cancel", "sin interfaz de elicitación", nombres)
            return self._res("cancel")
        req = {"origin": {"server": server_id}, "message": message, "fields": info["fields"], "schema": info["schema"]}
        try:
            resp = await asyncio.wait_for(self._handler(req), timeout=TIMEOUT_S)
        except Exception as exc:                             # noqa: BLE001 — timeout o fallo de la interfaz = el usuario no contestó
            self._audit(server_id, "cancel", f"gancho: {type(exc).__name__}", nombres)
            return self._res("cancel")
        action = resp.get("action") if isinstance(resp, dict) else None
        if action not in ("accept", "decline", "cancel"):
            self._audit(server_id, "cancel", "respuesta no válida", nombres)
            return self._res("cancel")
        if action != "accept":
            self._audit(server_id, action, "", nombres)
            return self._res(action)
        content = resp.get("content")
        err = _st.validate(content, info["schema"]) if isinstance(content, dict) else ["no es un objeto"]
        if err:                                              # lo que no cumple el esquema no se envía al servidor
            self._audit(server_id, "cancel", "contenido fuera del esquema", nombres)
            return self._res("cancel")
        self._audit(server_id, "accept", "", nombres)
        return self._res("accept", content)


ELICITATION = ElicitationGate()
