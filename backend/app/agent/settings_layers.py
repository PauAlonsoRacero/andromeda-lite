"""settings_layers.py — ajustes de Andromeda Code por capas: la persona → el proyecto → este equipo. Denegar manda siempre.

Capas (de menos a más específica): usuario (<datos>/settings.json) · proyecto (<raíz>/.andromeda/settings.json, versionado) ·
local (<raíz>/.andromeda/settings.local.json, personal: debe estar en .gitignore; si git lo sigue, se avisa).

  permissions.deny / permissions.ask  [reglas]  restringen · se UNEN de todas las capas; nada las levanta (deny > ask > allow)
  limits.max_rounds                             restringe · gana el MENOR
  permissions.allow  [reglas]                   AMPLÍA · desde el proyecto solo con carpeta de confianza Y huella SHA-256 del archivo aprobada
  permissions.defaultMode                       solo de la persona; un archivo del proyecto no puede fijar el modo
  checks.stop        «comando»                  comprobación que debe pasar para cerrar la tarea (gana la capa más específica)
  checks.after_edit  «comando» o [comandos]     lint, formato o tipos tras cada edición; `{file}` es el archivo editado
Los comandos de un archivo del proyecto son de un tercero: solo corren en carpeta de confianza y si son un ejecutor conocido
(agent/verify_step.classify); los de la persona corren tal cual, siempre dentro del aislamiento.
Cualquier otra clave, o una que parezca secreta, se ignora con aviso. Enlaces simbólicos, > 64 KiB o JSON que no sea un objeto: se ignora
el archivo entero. Las aprobaciones viven en <datos>/settings_approved.json (fuera del repositorio) y se vuelven a pedir si cambia.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

FILES = ("settings.json", "settings.local.json")
MAX_BYTES = 64 * 1024
RESTRICT_LISTS = ("permissions.deny", "permissions.ask")
LIMITS = ("limits.max_rounds",)
CHECKS = ("checks.stop", "checks.after_edit")
WIDEN = ("permissions.allow",)
MAX_CHECKS = 3
NEVER_FROM_PROJECT = ("permissions.defaultMode",)
CLI_KEYS = ("permission_mode",)        # lo lee el CLI (docs/cli.md): solo puede mover hacia `plan`; aquí no se reinterpreta
_SECRETO = re.compile(r"secret|token|password|passwd|credential|api[_-]?key|private[_-]?key|cookie", re.I)
_RULE = re.compile(r"^[\w*?\[\]-]+(?:\(.*\))?$")
_APPR = "settings_approved.json"


def _flat(d: dict, pre: str = "") -> dict:
    out = {}
    for k, v in (d or {}).items():
        key = f"{pre}{k}"
        if isinstance(v, dict) and key in ("permissions", "limits", "checks"):
            out.update(_flat(v, key + "."))
        else:
            out[key] = v
    return out


def _read(p: Path) -> tuple[dict | None, str | None, str | None]:
    """(datos, sha256, error). Archivo ausente → (None, None, None)."""
    if p.is_symlink():
        return None, None, f"{p.name}: es un enlace simbólico: se ignora"
    if not p.is_file():
        return None, None, None
    raw = p.read_bytes()
    if len(raw) > MAX_BYTES:
        return None, None, f"{p.name}: más de {MAX_BYTES // 1024} KiB: se ignora"
    try:
        d = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, None, f"{p.name}: JSON inválido: se ignora"
    if not isinstance(d, dict):
        return None, None, f"{p.name}: debe ser un objeto JSON: se ignora"
    return d, hashlib.sha256(raw).hexdigest(), None


def _tracked(root: Path, name: str) -> bool:
    try:
        from app.workspace import git
        git.run(root, ["ls-files", "--error-unmatch", "--", name])
        return True
    except Exception:                                  # noqa: BLE001 — sin git o no seguido
        return False


def _rules(v) -> list[str]:
    return [str(x).strip() for x in v if isinstance(x, str) and _RULE.match(str(x).strip())][:100] if isinstance(v, list) else []


def approved(data_dir, root: Path) -> dict:
    try:
        d = json.loads((Path(data_dir) / _APPR).read_text(encoding="utf-8"))
        v = d.get(str(Path(root).resolve())) if isinstance(d, dict) else None
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def approve(data_dir, root: Path, name: str, sha: str) -> dict:
    from app.platform_support.fsutil import atomic_write_json
    if name not in FILES:
        raise ValueError("archivo no admitido")
    _, actual, err = _read(Path(root) / ".andromeda" / name)
    if err or actual is None:
        raise FileNotFoundError(name)
    if actual != sha:
        raise ValueError("la huella no coincide: el archivo cambió; revísalo de nuevo")
    p = Path(data_dir) / _APPR
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    k = str(Path(root).resolve())
    d.setdefault(k, {})[name] = actual
    atomic_write_json(p, d)
    return d[k]


def resolve(root: Path | None, data_dir: Path, *, trusted: bool, user: dict | None = None) -> dict:
    """Valor efectivo y su ORIGEN por clave, más lo ignorado y lo pendiente de aprobación."""
    if user is None:
        user = (_read(Path(data_dir) / "settings.json")[0] or {})
    capas = [("usuario", _flat(user), None, None)]
    ignored, pending = [], []
    if root is not None:
        aprob = approved(data_dir, root)
        for name in FILES:
            d, sha, err = _read(Path(root) / ".andromeda" / name)
            if err:
                ignored.append({"file": name, "key": "", "why": err})
            if d is None:
                continue
            scope = "local" if name.endswith(".local.json") else "proyecto"
            if scope == "local":
                if _tracked(Path(root), f".andromeda/{name}"):
                    ignored.append({"file": name, "key": "", "why": "settings.local.json está en git: debería estar en .gitignore"})
            capas.append((scope, _flat(d), name, sha if trusted and aprob.get(name) == sha else None))
            amplia = [k for k in _flat(d) if k in WIDEN and _flat(d)[k]]
            if amplia and not (trusted and aprob.get(name) == sha):
                pending.append({"file": name, "sha256": sha, "keys": amplia, "values": {k: _flat(d)[k] for k in amplia}, "trusted": trusted, "changed": name in aprob})
    eff: dict = {k: [] for k in RESTRICT_LISTS + WIDEN}
    src: dict = {}
    for scope, d, name, ok_sha in capas:
        for k, v in d.items():
            if _SECRETO.search(k):
                ignored.append({"file": name or "usuario", "key": k, "why": "clave con aspecto de secreto: no se lee de aquí"})
                continue
            if name is not None and k in NEVER_FROM_PROJECT:
                ignored.append({"file": name, "key": k, "why": "un archivo del proyecto no puede fijar el modo de permisos"})
                continue
            if k in RESTRICT_LISTS:
                nuevas = [r for r in _rules(v) if r not in eff[k]]
                eff[k] += nuevas
                if nuevas:
                    src.setdefault(k, []).append(scope)
            elif k in LIMITS:
                try:
                    n = int(v)
                except (TypeError, ValueError):
                    ignored.append({"file": name or "usuario", "key": k, "why": "debe ser un entero"})
                    continue
                if n > 0 and (eff.get(k) is None or n < eff[k]):
                    eff[k], src[k] = n, [scope]
            elif k in CHECKS:
                if name is not None and not trusted:
                    continue
                cmds = [str(x).strip()[:300] for x in (v if isinstance(v, list) else [v]) if isinstance(x, str) and x.strip()][:MAX_CHECKS]
                eff[k], src[k] = cmds, [scope]                  # [] en una capa más específica lo apaga
            elif k in WIDEN:
                if name is not None and ok_sha is None:
                    continue                                    # pendiente (ya listado) o carpeta sin confianza
                vals = _rules(v)
                eff[k] += [x for x in vals if x not in eff[k]]
                if vals:
                    src.setdefault(k, []).append(scope)
            elif k in NEVER_FROM_PROJECT:
                eff[k], src[k] = str(v), [scope]
            elif k not in CLI_KEYS:
                ignored.append({"file": name or "usuario", "key": k, "why": "clave desconocida: se ignora"})
    deny = set(eff["permissions.deny"])
    eff["permissions.allow"] = [r for r in eff["permissions.allow"] if r not in deny]    # un deny no lo levanta nadie
    return {"effective": eff, "sources": src, "ignored": ignored, "pending": pending, "trusted": trusted}


def engine_rules(res: dict) -> list[str]:
    """Reglas para PermissionEngine (block > ask > allow por orden del motor)."""
    e = res["effective"]
    return ([f"block:{r}" for r in e["permissions.deny"]] + [f"ask:{r}" for r in e["permissions.ask"]]
            + [f"allow:{r}" for r in e["permissions.allow"]])


def parsed_rules(res: dict) -> list:
    from app.agent.permissions import parse_rule
    out = []
    for r in engine_rules(res):
        try:
            out.append(parse_rule(r))
        except ValueError:
            continue
    return out


def checks(res: dict, key: str) -> tuple[list[str], bool]:
    """(comandos, ¿los escribió la persona?) de `checks.stop` o `checks.after_edit`."""
    return list(res["effective"].get(key) or []), res["sources"].get(key) == ["usuario"]
