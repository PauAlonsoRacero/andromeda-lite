"""mcp/oauth.py — NEW-107: cadena de confianza OAuth para conectores MCP remotos (validación; sin transporte HTTP propio).

Hoy los conectores remotos se ejecutan por `mcp-remote` (versión fija) como proceso stdio y el OAuth lo hace ese proceso. Este
módulo es la capa que Andromeda aplica cuando ella misma gestione la autorización (MCP authorization, 2025-11-25):
  · Discovery: Protected Resource Metadata (RFC 9728) y Authorization Server Metadata (RFC 8414) SOLO por `safe_fetch` con https
    exigido en cada salto, IP pública validada y conexión fijada a esa IP (DNS rebinding), redirecciones validadas una a una.
    `resource` del PRM debe ser el recurso pedido; `issuer` del AS debe ser exactamente el anunciado; endpoints https y públicos;
    PKCE S256 obligatorio. Sin excepciones locales para discovery: la ÚNICA excepción local explícita es el redirect_uri de
    loopback por IP literal (RFC 8252: 127.0.0.1 / [::1]).
  · Autorización: `state` aleatorio de UN uso, ligado a owner + servidor + cliente + issuer + recurso, con caducidad; consentimiento
    por (owner, servidor, cliente) antes de abrir el navegador; scopes mínimos: el del desafío o los pedidos; todos los del servidor
    solo con decisión explícita (`accept_all`).
  · Callback: `iss` (RFC 9207) obligatorio si el AS lo anuncia y siempre igual al issuer si viene; state repetido/caducado/de otro
    owner ⇒ rechazo.
  · Token: `resource` (RFC 8707) en la petición; un JWT con `aud` que no incluye el recurso se rechaza; el token queda ligado a
    (owner, recurso) y solo se entrega como cabecera para ESE recurso: nunca se reenvía a otro servidor (no passthrough).
  · Handle ≠ autorización: el handle es opaco; usarlo exige el owner verificado que lo creó.
  · Nada secreto a los registros: tokens, code, verifier y state no se escriben nunca; `redact()` los tapa en texto ajeno.
ESTADO (auditoría 3-dic, ADR-018): RESERVADO / NO ACTIVO. Ningún código de producción importa este módulo: los remotos van por
`mcp-remote` y es ese proceso quien hace el OAuth, así que esta cadena de confianza NO es un control activo de Andromeda (solo la
cubren sus tests). No cuentes NEW-107 como control vigente hasta cablearlo con un flujo de UI de autorización decidido.
Versión de protocolo fijada (`PROTOCOL_VERSION`): «latest» de la especificación no es un pin.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode, urlparse

from app.core import safe_fetch
from app.mcp.protocol import INITIALIZE_VERSION

log = logging.getLogger("andromeda.mcp.oauth")

PROTOCOL_VERSION = INITIALIZE_VERSION            # cabecera MCP-Protocol-Version: fecha exacta, nunca «latest»
STATE_TTL = 600.0
JSON_CT = frozenset({"application/json"})


class OAuthError(Exception):
    """Fallo de la cadena de confianza (falla cerrado). El mensaje nunca lleva secretos."""


class ConsentRequired(OAuthError):
    pass


class ScopeDecisionRequired(OAuthError):
    pass


# ── validación de URLs ───────────────────────────────────────────────────────────────────────────────────────────────
def _canon_resource(url: str) -> str:
    u = urlparse(url)
    if u.scheme != "https" or not u.hostname or u.fragment or u.username or u.password:
        raise OAuthError("recurso no válido: https, sin fragmento ni credenciales")
    port = f":{u.port}" if u.port and u.port != 443 else ""
    return f"https://{u.hostname.lower()}{port}{u.path.rstrip('/') if u.path not in ('', '/') else ''}"


async def check_endpoint(url: str, resolve=safe_fetch.resolver) -> str:
    """Endpoint del AS (authorization/token/registration): https y que resuelva solo a IP públicas (misma regla que safe_fetch)."""
    if not isinstance(url, str) or urlparse(url).scheme != "https":
        raise OAuthError("endpoint OAuth sin https")
    try:
        await safe_fetch.validar_url(url, resolve)
    except safe_fetch.FetchBlocked as exc:
        raise OAuthError(f"endpoint OAuth bloqueado: {exc}") from None
    return url


def check_redirect_uri(uri: str) -> str:
    """Excepción local EXPLÍCITA: loopback por IP literal (RFC 8252 §7.3) o https. Nunca `localhost` por nombre ni otras IP."""
    u = urlparse(uri)
    if u.fragment or u.username or u.password or not u.hostname:
        raise OAuthError("redirect_uri no válido")
    if u.scheme == "https":
        return uri
    if u.scheme == "http":
        try:
            ip = ipaddress.ip_address(u.hostname)
        except ValueError:
            raise OAuthError("redirect_uri http solo a 127.0.0.1 o [::1]") from None
        if ip.is_loopback and str(ip) in ("127.0.0.1", "::1"):
            return uri
    raise OAuthError("redirect_uri no permitido")


async def _get_json(url: str, resolve, client_factory) -> dict:
    try:
        r = await safe_fetch.fetch(url, resolve=resolve, client_factory=client_factory, allowed_ct=JSON_CT, require_https=True)
    except safe_fetch.FetchBlocked as exc:
        raise OAuthError(f"discovery bloqueado: {exc}") from None
    if r["status"] != 200:
        raise OAuthError(f"discovery: HTTP {r['status']}")
    try:
        d = json.loads(r["body"].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise OAuthError("discovery: JSON no válido") from None
    if not isinstance(d, dict):
        raise OAuthError("discovery: se esperaba un objeto")
    return d


def _well_known(base: str, suffix: str) -> str:
    u = urlparse(base)
    path = u.path.rstrip("/")
    return f"https://{u.netloc}/.well-known/{suffix}{path}"


@dataclass(frozen=True)
class ServerAuth:
    resource: str
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    scopes_supported: tuple[str, ...]
    iss_param_supported: bool
    registration_endpoint: str | None = None


async def discover(resource_url: str, *, resource_metadata_url: str | None = None, resolve=safe_fetch.resolver,
                   client_factory=None) -> ServerAuth:
    resource = _canon_resource(resource_url)
    prm_url = resource_metadata_url or _well_known(resource, "oauth-protected-resource")
    prm = await _get_json(prm_url, resolve, client_factory)
    got = prm.get("resource")
    if not isinstance(got, str) or _canon_resource(got) != resource:
        raise OAuthError("el metadato del recurso anuncia otro `resource`")
    servers = prm.get("authorization_servers") or []
    if not servers or not isinstance(servers[0], str):
        raise OAuthError("el recurso no anuncia servidor de autorización")
    issuer = servers[0]
    if urlparse(issuer).scheme != "https":
        raise OAuthError("issuer sin https")
    asm = await _get_json(_well_known(issuer, "oauth-authorization-server"), resolve, client_factory)
    if asm.get("issuer") != issuer:                                  # RFC 8414 §3.3: igualdad exacta
        raise OAuthError("el `issuer` de los metadatos no coincide con el anunciado")
    if "S256" not in (asm.get("code_challenge_methods_supported") or []):
        raise OAuthError("el servidor no anuncia PKCE S256")
    auth_ep = await check_endpoint(asm.get("authorization_endpoint"), resolve)
    tok_ep = await check_endpoint(asm.get("token_endpoint"), resolve)
    reg = asm.get("registration_endpoint")
    if reg is not None:
        reg = await check_endpoint(reg, resolve)
    scopes = tuple(str(s) for s in (prm.get("scopes_supported") or asm.get("scopes_supported") or []))
    return ServerAuth(resource, issuer, auth_ep, tok_ep, scopes, bool(asm.get("authorization_response_iss_parameter_supported")), reg)


def choose_scopes(*, requested=None, supported=(), challenge: str | None = None, accept_all: bool = False) -> list[str]:
    """Mínimos: el `scope` del desafío WWW-Authenticate, o lo que pidió el conector. Todos los soportados SOLO con decisión."""
    if challenge:
        return challenge.split()
    if requested:
        return list(requested)
    if supported and accept_all:
        return list(supported)
    if not supported:
        return []
    raise ScopeDecisionRequired("el servidor no indica el mínimo: decide explícitamente si concedes todos sus scopes")


# ── estado de autorización, consentimiento y tokens ──────────────────────────────────────────────────────────────────
@dataclass
class _Pending:
    owner: str
    server_id: str
    client_id: str
    auth: ServerAuth
    redirect_uri: str
    scopes: tuple[str, ...]
    verifier: str
    expires: float


@dataclass
class _Token:
    owner: str
    server_id: str
    resource: str
    client_id: str
    access_token: str = field(repr=False)
    scopes: tuple[str, ...] = ()
    expires: float | None = None
    refresh_token: str | None = field(default=None, repr=False)


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _jwt_aud(token: str):
    """`aud` de un JWT (sin verificar firma: eso es cosa del servidor de recursos). No JWT ⇒ None (token opaco)."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, TypeError):
        return None
    return payload.get("aud") if isinstance(payload, dict) else None


class OAuthBroker:
    def __init__(self, clock=time.time) -> None:
        self._now = clock
        self._lock = threading.Lock()
        self._pending: dict[str, _Pending] = {}
        self._consents: set[tuple[str, str, str]] = set()
        self._tokens: dict[str, _Token] = {}

    # consentimiento por cliente
    def grant_consent(self, owner: str, server_id: str, client_id: str) -> None:
        with self._lock:
            self._consents.add((owner, server_id, client_id))

    def revoke_consent(self, owner: str, server_id: str, client_id: str) -> None:
        with self._lock:
            self._consents.discard((owner, server_id, client_id))
            for h in [h for h, t in self._tokens.items() if (t.owner, t.server_id, t.client_id) == (owner, server_id, client_id)]:
                self._tokens.pop(h)

    def begin(self, *, owner: str, server_id: str, client_id: str, auth: ServerAuth, redirect_uri: str, scopes) -> tuple[str, str]:
        """→ (URL de autorización, state). Exige consentimiento previo del owner para ESTE cliente y servidor."""
        if not owner:
            raise OAuthError("owner vacío")
        with self._lock:
            if (owner, server_id, client_id) not in self._consents:
                raise ConsentRequired("falta el consentimiento del usuario para este cliente")
        check_redirect_uri(redirect_uri)
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
        with self._lock:
            now = self._now()
            for s in [s for s, p in self._pending.items() if p.expires < now]:
                self._pending.pop(s)
            self._pending[state] = _Pending(owner, server_id, client_id, auth, redirect_uri, tuple(scopes), verifier, now + STATE_TTL)
        q = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "state": state,
             "code_challenge": challenge, "code_challenge_method": "S256", "resource": auth.resource}
        if scopes:
            q["scope"] = " ".join(scopes)
        log.info("OAuth MCP: autorización iniciada para %s", server_id)
        return f"{auth.authorization_endpoint}?{urlencode(q)}", state

    def complete(self, params: dict, *, owner: str) -> dict:
        """Valida el callback. El state se CONSUME aunque falle la validación (un solo uso)."""
        state = str(params.get("state") or "")
        with self._lock:
            p = self._pending.pop(state, None)
        if p is None:
            raise OAuthError("state desconocido o ya usado")
        if p.expires < self._now():
            raise OAuthError("state caducado")
        if p.owner != owner:
            raise OAuthError("el callback no pertenece a este usuario")
        iss = params.get("iss")
        if iss is None and p.auth.iss_param_supported:
            raise OAuthError("falta `iss` en la respuesta de autorización (RFC 9207)")
        if iss is not None and iss != p.auth.issuer:
            raise OAuthError("`iss` de la respuesta no es el servidor de autorización esperado")
        if params.get("error"):
            raise OAuthError("el servidor de autorización denegó la petición")
        code = params.get("code")
        if not code:
            raise OAuthError("respuesta sin code")
        return {"pending": p, "code": str(code)}

    def token_request(self, completed: dict) -> dict:
        """Cuerpo del intercambio (authorization_code + PKCE + resource). Se envía con safe_fetch.post(require_https=True)."""
        p: _Pending = completed["pending"]
        return {"grant_type": "authorization_code", "code": completed["code"], "redirect_uri": p.redirect_uri,
                "client_id": p.client_id, "code_verifier": p.verifier, "resource": p.auth.resource}

    async def exchange(self, completed: dict, *, resolve=safe_fetch.resolver, client_factory=None) -> str:
        p: _Pending = completed["pending"]
        try:
            r = await safe_fetch.post(p.auth.token_endpoint, self.token_request(completed), resolve=resolve,
                                      client_factory=client_factory, allowed_ct=JSON_CT, require_https=True)
        except safe_fetch.FetchBlocked as exc:
            raise OAuthError(f"intercambio bloqueado: {exc}") from None
        try:
            body = json.loads(r["body"].decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise OAuthError("respuesta de token no válida") from None
        if r["status"] != 200 or not isinstance(body, dict):
            raise OAuthError(f"intercambio rechazado (HTTP {r['status']})")
        return self.accept_token(p, body)

    def accept_token(self, p: _Pending, body: dict) -> str:
        """Valida la respuesta del token y lo guarda ligado a (owner, recurso). Devuelve un handle opaco."""
        tok = body.get("access_token")
        if not isinstance(tok, str) or not tok:
            raise OAuthError("respuesta sin access_token")
        if str(body.get("token_type", "")).lower() != "bearer":
            raise OAuthError("token_type no soportado")
        aud = _jwt_aud(tok)
        if aud is not None:
            auds = [aud] if isinstance(aud, str) else list(aud) if isinstance(aud, list) else []
            try:
                ok = any(_canon_resource(a) == p.auth.resource for a in auds if isinstance(a, str))
            except OAuthError:
                ok = False
            if not ok:
                raise OAuthError("el token es para otro destinatario (audience)")
        granted = tuple(str(body.get("scope", "")).split()) or p.scopes
        exp = body.get("expires_in")
        handle = secrets.token_urlsafe(24)
        with self._lock:
            self._tokens[handle] = _Token(p.owner, p.server_id, p.auth.resource, p.client_id, tok, granted,
                                          self._now() + float(exp) if isinstance(exp, int | float) else None,
                                          body.get("refresh_token") if isinstance(body.get("refresh_token"), str) else None)
        log.info("OAuth MCP: token aceptado para %s (scopes: %d)", p.server_id, len(granted))
        return handle

    def authorization_header(self, handle: str, *, owner: str, resource: str) -> dict:
        """Cabecera Authorization SOLO para el recurso y el owner del token. Handle ajeno/otro recurso ⇒ OAuthError."""
        with self._lock:
            t = self._tokens.get(handle)
        if t is None:
            raise OAuthError("handle desconocido")
        if t.owner != owner:
            raise OAuthError("el handle no pertenece a este usuario")
        if _canon_resource(resource) != t.resource:
            raise OAuthError("token de otro recurso: no se reenvía (no passthrough)")
        if t.expires is not None and t.expires < self._now():
            raise OAuthError("token caducado")
        return {"Authorization": f"Bearer {t.access_token}", "MCP-Protocol-Version": PROTOCOL_VERSION}

    def redact(self, text: str) -> str:
        """Tapa cualquier token guardado que aparezca en un texto (registros, errores de terceros)."""
        out = str(text)
        with self._lock:
            vals = [v for t in self._tokens.values() for v in (t.access_token, t.refresh_token) if v]
        for v in vals:
            out = out.replace(v, "[REDACTED]")
        return out
