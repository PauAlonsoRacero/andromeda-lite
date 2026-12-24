"""
Comprobación de actualizaciones (REL-05).

  GET /api/updates/check  → compara la versión local con la última release publicada en GitHub. No envía ningún dato del usuario;
                            solo hace peticiones de lectura a la API pública de GitHub. Falla en silencio si no hay conexión
                            (Andromeda funciona igual sin esto) y NUNCA instala nada: la descarga y la instalación son manuales.

Repositorio: el público canónico (`CANONICAL_REPO`). `ANDROMEDA_GITHUB_REPO` solo se respeta en desarrollo (ANDROMEDA_ENVIRONMENT=development);
en cualquier otro caso se ignora, para que un entorno manipulado no pueda apuntar el actualizador a otro sitio.

Autoría: el hash de la misma release no la prueba. `SHA256SUMS` va firmado (`SHA256SUMS.sig`, Ed25519; ver core/update_verify.py) y solo con
firma válida se marcan los hashes como de confianza (`hash_trusted`). Con firma inválida no se ofrece ninguna descarga.
Notas: se devuelven como texto inerte (sin HTML, imágenes ni enlaces que no sean https).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.security.update_verify import bind_release, sanitize_notes, sums_hash_of, verify_sums
from app.middleware_security import is_development

logger = logging.getLogger("andromeda.updates")
router = APIRouter(prefix="/api/updates", tags=["Updates"])

CANONICAL_REPO = "PauAlonsoRacero/andromeda-lite"
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}/[A-Za-z0-9._-]{1,100}$")
_TIMEOUT = 4.0
_MAX_SUMS, _MAX_SIG, _MAX_STATUS = 200_000, 1_000, 20_000


def repo() -> str:
    """Repositorio del que se leen las releases: el canónico; otro solo en desarrollo."""
    over = os.environ.get("ANDROMEDA_GITHUB_REPO", "").strip()
    if over.upper().startswith("YOUR_USER/"):                  # DBG-020: marcador copiado de .env.example sin editar
        logger.warning("ANDROMEDA_GITHUB_REPO sigue con el marcador de .env.example (%s): se usa el repositorio canónico", over)
        return CANONICAL_REPO
    if over and over != CANONICAL_REPO:
        if is_development() and _REPO_RE.match(over):
            return over
        logger.debug("ANDROMEDA_GITHUB_REPO ignorada fuera de desarrollo")
    return CANONICAL_REPO


GITHUB_REPO = CANONICAL_REPO          # compatibilidad: usa repo() para el valor efectivo

# Qué hacer a mano según la plataforma y lo que sabemos de la firma DE ESA release (ver `release-status.json`).
MANUAL = {
    "darwin": "Andromeda para macOS todavía no está firmada ni notarizada: tras descargarla, abre con clic derecho → Abrir "
              "(o Ajustes del Sistema → Privacidad y seguridad → «Abrir igualmente»).",
    "win32": "Si Windows SmartScreen avisa de «editor desconocido», elige «Más información» → «Ejecutar de todos modos» "
             "solo si la huella SHA-256 coincide con la de abajo.",
    "linux": "Comprueba la huella SHA-256 antes de ejecutar el instalador.",
}
_SO_ASSET = {"darwin": (".dmg", ".zip", "mac"), "win32": (".exe", ".msi", "win"), "linux": (".appimage", ".deb", ".tar.gz", "linux")}
_SO_SIGN = {"darwin": "macos", "win32": "windows", "linux": "linux"}


def manual_steps(platform: str, signing: str) -> str:
    """Texto veraz según el estado de firma del instalador: `signed`, `unsigned` o `unknown` (no se pudo comprobar)."""
    if signing == "signed" and platform in ("darwin", "win32"):
        return "El instalador está firmado: el sistema debería abrirlo sin avisos. Si aparece un aviso, no continúes y comprueba la huella SHA-256."
    if signing == "unknown":
        return "No se ha podido comprobar si el instalador está firmado: " + MANUAL.get(platform, "comprueba la huella SHA-256 antes de ejecutarlo.")
    return MANUAL.get(platform, "")


def parse_sha256sums(texto: str) -> dict[str, str]:
    """`SHA256SUMS` de la release: «<hash>  <archivo>» por línea."""
    out = {}
    for ln in (texto or "").splitlines():
        partes = ln.strip().split(None, 1)
        if len(partes) == 2 and len(partes[0]) == 64 and all(c in "0123456789abcdefABCDEF" for c in partes[0]):
            out[partes[1].lstrip("*").strip()] = partes[0].lower()
    return out


def pick_assets(assets: list[dict], sums: dict[str, str], platform: str) -> list[dict]:
    """Instaladores de esta plataforma con su huella. No se descarga ni se instala nada."""
    claves = _SO_ASSET.get(platform, ())
    elegidos = []
    for a in assets or []:
        n = (a.get("name") or "")
        if n.startswith("SHA256SUMS") or n.endswith((".sbom.json", ".cdx.json")) or n == "release-status.json":
            continue
        if any(k in n.lower() for k in claves):
            elegidos.append({"name": n, "size": a.get("size"), "url": a.get("browser_download_url"),
                             "sha256": sums.get(n)})
    return elegidos


def _parse_version(v: str) -> tuple[int, ...]:
    """Convierte 'v2.12.0' o '2.12.0' en (2, 12, 0) para comparar."""
    v = (v or "").lstrip("vV").strip()
    parts = []
    for chunk in v.split("."):
        num = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts) or (0,)


def _own(url: str | None, r: str, prefix: str) -> str | None:
    """Una URL solo se ofrece si cuelga del repositorio canónico de GitHub (un JSON manipulado no puede llevar a otro sitio)."""
    return url if isinstance(url, str) and url.startswith(f"https://github.com/{r}/{prefix}") else None


async def _get(c, url: str, limit: int) -> bytes | None:
    """V2-REL-01: lectura en streaming con tope duro (antes se descargaba todo y se medía después)."""
    try:
        async with c.stream("GET", url) as r:
            if r.status_code != 200:
                return None
            try:
                if int(r.headers.get("content-length", 0)) > limit:
                    return None
            except ValueError:
                return None
            buf = bytearray()
            async for trozo in r.aiter_bytes():
                buf += trozo
                if len(buf) > limit:
                    return None
            return bytes(buf)
    except Exception as e:                                             # noqa: BLE001 — sin ruido: el usuario no necesita la traza
        logger.debug("descarga de %s fallida: %s", url.rsplit("/", 1)[-1], type(e).__name__)
        return None


def _signing_state(status_bytes: bytes | None, sums_text: str, trusted: bool, platform: str) -> str:
    """`signed`/`unsigned` solo si `release-status.json` está cubierto por la firma de SHA256SUMS; si no, `unknown`."""
    if not (trusted and status_bytes):
        return "unknown"
    if sums_hash_of(sums_text, "release-status.json") != hashlib.sha256(status_bytes).hexdigest():
        return "unknown"
    try:
        v = json.loads(status_bytes).get("signing", {}).get(_SO_SIGN.get(platform, ""))
    except (ValueError, AttributeError):
        return "unknown"
    return v if v in ("signed", "unsigned") else "unknown"


@router.get("/check")
async def check_updates(request: Request) -> JSONResponse:
    settings = request.app.state.settings
    current = getattr(settings, "app_version", "0.0.0")
    r_ = repo()
    base = {"update_available": False, "current": current}

    url = f"https://api.github.com/repos/{r_}/releases/latest"
    from app.security.netpolicy import OfflineError, guarded_client, policy
    try:
        policy.guard("comprobar actualizaciones", url)
    except OfflineError:                                     # modo «Sin red»: ni se intenta
        return JSONResponse(content={**base, "checked": False, "reason": "offline"})
    try:
        async with guarded_client("comprobar actualizaciones", timeout=_TIMEOUT, trust_env=True) as c:
            r = await c.get(url, headers={"Accept": "application/vnd.github+json"})
        if r.status_code != 200:
            # Sin releases todavía, repo privado o límite de peticiones: no es un error.
            return JSONResponse(content={**base, "checked": True, "reason": "no_release"})
        data = r.json()
        if not isinstance(data, dict):
            return JSONResponse(content={**base, "checked": False, "reason": "unreachable"})
        latest = str(data.get("tag_name") or data.get("name") or "")
        available = _parse_version(latest) > _parse_version(current)
        html_url = _own(data.get("html_url"), r_, "releases") or f"https://github.com/{r_}/releases/latest"
        out = {**base, "update_available": available, "latest": latest.lstrip("vV")[:40], "url": html_url, "notes": sanitize_notes(data.get("body")),
               "notes_url": html_url, "channel": "stable",            # `releases/latest` no incluye prereleases
               "install": "manual",                                  # Andromeda nunca se instala sola
               "checked": True}
        if not available:
            return JSONResponse(content=out)
        assets = [a for a in data.get("assets", []) if isinstance(a, dict)]
        byname = {str(a.get("name")): _own(a.get("browser_download_url"), r_, "releases/download/") for a in assets}
        sums_text, status_bytes, status = "", None, "unsigned"
        async with guarded_client("descargar firmas de actualización", timeout=_TIMEOUT, follow_redirects=True, trust_env=True) as c2:
            sums_b = await _get(c2, byname["SHA256SUMS"], _MAX_SUMS) if byname.get("SHA256SUMS") else None
            if sums_b is None:
                status = "unsigned" if not byname.get("SHA256SUMS") else "unreachable"
            else:
                sums_text = sums_b.decode("utf-8", "replace")
                sig_b = await _get(c2, byname["SHA256SUMS.sig"], _MAX_SIG) if byname.get("SHA256SUMS.sig") else None
                status = verify_sums(sums_b, sig_b.decode("ascii", "ignore") if sig_b else None)
                if status == "verified" and byname.get("release-status.json"):
                    status_bytes = await _get(c2, byname["release-status.json"], _MAX_STATUS)
        bind = "n/a"
        if status == "verified":                  # anti-rollback: la firma debe ligar la release a su tag y no bajar de versión
            bind = bind_release(sums_text, status_bytes, latest, current)
            if bind != "ok":
                status = "invalid" if bind in ("tag_mismatch", "rollback") else "unbound"
        sums = parse_sha256sums(sums_text) if status != "invalid" else {}
        trusted = status == "verified"
        plat = sys.platform
        signing = _signing_state(status_bytes, sums_text, trusted, plat)
        installers = [] if status == "invalid" else [
            {**i, "url": _own(i["url"], r_, "releases/download/"), "hash_trusted": trusted and bool(i["sha256"]),
             "confirm_required": not trusted}
            for i in pick_assets(assets, sums, plat)]
        out.update({"sha256sums_url": byname.get("SHA256SUMS"), "installers": installers, "authenticity": status, "signing": signing,
                    # Fail-closed: sin firma verificada (no_key, unsigned, unbound, unreachable…) la release es «sin verificar» y
                    # NO se ofrece instalar sin confirmación explícita del usuario (la instalación sigue siendo siempre manual).
                    "verified": trusted, "unverified": not trusted, "release_binding": bind,
                    "install_requires_confirmation": not trusted,
                    "platform": plat, "manual_steps": manual_steps(plat, signing)})
        return JSONResponse(content=out)
    except Exception as e:                                           # noqa: BLE001
        logger.debug("No se pudo comprobar actualizaciones: %s", type(e).__name__)
        return JSONResponse(content={**base, "checked": False, "reason": "unreachable"})      # falla en silencio: la app funciona igual
