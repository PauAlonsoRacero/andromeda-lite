"""Ámbito de red aplicado por las descargas durante la ejecución de una skill."""

import contextvars
from contextlib import contextmanager
from urllib.parse import urlparse


_SCOPE: contextvars.ContextVar = contextvars.ContextVar("andromeda_skill_net", default=None)


class NetworkDenied(Exception):
    pass


def _host_match(host: str, pat: str) -> bool:
    h = (host or "").lower().rstrip(".")
    return h.endswith(pat[1:]) if pat.startswith("*.") else h == pat


def host_allowed(host: str, method: str, scope: list[dict]) -> bool:
    return any(_host_match(host, d["host"]) and method.upper() in d["methods"] for d in scope)


@contextmanager
def use_scope(scope: list[dict] | None, label: str = ""):
    tok = _SCOPE.set(None if scope is None else {"scope": scope, "label": label})
    try:
        yield
    finally:
        _SCOPE.reset(tok)


def check_url(url: str, method: str = "GET") -> None:
    """Llamado por safe_fetch antes de CADA conexión (redirecciones incluidas). Sin ámbito activo: no hace nada."""
    cur = _SCOPE.get()
    if cur is None:
        return
    host = urlparse(url).hostname or ""
    if not host_allowed(host, method, cur["scope"]):
        quien = f" de la skill «{cur['label']}»" if cur.get("label") else ""
        raise NetworkDenied(f"«{host}» no está entre los destinos declarados{quien}")
