"""Política de CLI por perfiles — Fase 13 · H4 (SOLO el motor de decisión; NO ejecuta nada).

Capas: sandbox obligatorio → argv sin shell → entorno depurado → DENY → ALLOW → ASK → salida contaminada → registro.
Aquí viven las capas que se pueden verificar sin sandbox: argv, DENY/ALLOW/ASK y depuración de entorno. La ejecución en sandbox NO está
implementada: sin ella `decide()` devuelve «disabled» y la herramienta no se ofrece (regla de la fase: el CLI nunca corre sin sandbox).
"""
from __future__ import annotations

from app.platform_support.fastyaml import safe_load
from app.platform_support.paths import bundle_config
import copy
import fnmatch
import shlex
from pathlib import Path


PROFILES_DIR = bundle_config() / "cli_profiles"
_SHELL_META = set(";|&`$<>()\n\\")


# PERF-ARCH: build_registry → register_cli_tool → installed_profiles parseaba los 8 YAML en CADA turno del agente (~70 % del
# trabajo del turno fuera del modelo). Caché por (ruta, mtime_ns, tamaño): un perfil editado se vuelve a leer; se entrega una
# copia para que nadie modifique la caché.
_CACHE: dict[str, tuple[tuple[int, int], dict | None]] = {}


def load_profile(name: str, base: Path | None = None) -> dict | None:
    p = (base or PROFILES_DIR) / f"{name}.yaml"
    try:
        st = p.stat()
        firma = (st.st_mtime_ns, st.st_size)
        hit = _CACHE.get(str(p))
        if hit is not None and hit[0] == firma:
            return copy.deepcopy(hit[1])
        d = safe_load(p.read_text(encoding="utf-8"))
        d = d if isinstance(d, dict) and d.get("binary") else None
        _CACHE[str(p)] = (firma, d)
        return copy.deepcopy(d)
    except Exception:          # noqa: BLE001 — perfil ilegible o ausente = sin perfil (la CLI no se ofrece)
        return None


def parse_argv(command: str) -> list[str] | None:
    """argv sin shell. None si el texto trae metacaracteres de shell (encadenado, redirección, sustitución)."""
    if any(c in _SHELL_META for c in command):
        return None
    try:
        return shlex.split(command)
    except ValueError:
        return None


def _match(rule: dict, args: list[str], *, loose: bool = False) -> bool:
    """`loose` (DENY): los tokens de `sub` pueden aparecer en orden entre otros posicionales, así un flag global con valor delante
    (`aws --region x s3 rm`) no esconde el subcomando. ALLOW es estricto: ante la duda cae en ASK."""
    if "flag" in rule:
        return any(a == rule["flag"] or a.startswith(rule["flag"] + "=") for a in args)
    sub = rule.get("sub") or []
    if loose:
        it = iter(a for a in args if not a.startswith("-"))
        return bool(sub) and all(any(fnmatch.fnmatchcase(a, pat) for a in it) for pat in sub)
    pos = [a for a in args if not a.startswith("-")][: len(sub)]
    return len(pos) == len(sub) and all(fnmatch.fnmatchcase(a, pat) for a, pat in zip(pos, sub, strict=True))


def _has_scheme(arg: str) -> bool:
    """True si el argumento (o el valor de `--flag=valor`) contiene `esquema://`."""
    v = arg.split("=", 1)[1] if arg.startswith("-") and "=" in arg else arg
    return "://" in v


def scrub_env(env: dict, profile: dict) -> dict:
    keep = set(profile.get("env_allow") or [])
    return {k: v for k, v in env.items() if k in keep}


def decide(command: str, profile: dict | None, *, sandbox: bool) -> tuple[str, str]:
    """('deny'|'allow'|'ask'|'disabled', motivo). Orden: sandbox → argv → DENY → ALLOW → ASK."""
    if not sandbox:
        return "disabled", "sin sandbox el CLI no se ejecuta"
    if not profile:
        return "deny", "no hay perfil para este binario"
    argv = parse_argv(command)
    if not argv:
        return "deny", "metacaracteres de shell o comando vacío"
    if argv[0] != profile["binary"]:
        return "deny", f"solo se admite «{profile['binary']}»"
    args = argv[1:]
    # Un valor con esquema (file://, fileb://, http://…) hace que la CLI lea/envíe contenido ajeno al comando: nunca se permite
    # automáticamente. Se baja de ALLOW a ASK (DENY sigue ganando). Perfiles pueden desactivarlo con `allow_url_args: true`.
    url_arg = (not profile.get("allow_url_args")) and any(_has_scheme(a) for a in args)
    for r in profile.get("deny") or []:
        if _match(r, args, loose=True):
            return "deny", f"regla DENY {r}"
    for r in profile.get("allow") or []:
        if _match(r, args):
            if url_arg:
                return "ask", "argumento con esquema (file://, fileb://, http…): requiere confirmación del usuario"
            return "allow", f"regla ALLOW {r}"
    return "ask", "no está en la lista: requiere confirmación del usuario"
