"""agent/recipes.py — CC-06: recetas de EJECUCIÓN y VERIFICACIÓN por proyecto (`/run`, `/verify`), versionables y con reaprobación.

Fuentes (todas dentro del repositorio, por eso NO son de confianza hasta que la persona las apruebe):
  · `.andromeda/recipes.json`: {"recipes": [{"name": "run"|"verify"|…, "command": "…", "port": 5173, "description": "…"}]}
  · `.andromeda/launch.json` (HAR-A03): cada configuración es una receta `run` (la primera) o `run:<nombre>`.
  · `verify: <comando>` en ANDROMEDA.md/AGENTS.md (la misma línea que ya usa el cierre de verificación).

Contrato (G-12: ningún texto concede permisos):
  · Una receta solo describe QUÉ comando usar. La ejecución sigue siendo `run_command` (sandbox del SO + aprobación por comando, sin
    saltarse nada). Aprobar una receta NO aprueba ejecutarla: solo la reconoce como la receta canónica del proyecto.
  · La aprobación guarda la HUELLA (nombre + comando + puerto) FUERA del repositorio. Si la receta cambia → estado `changed` y no se
    ofrece hasta que la persona la reapruebe. Recetas nuevas → `new`.
  · Sin secretos: se rechaza una receta con asignaciones de entorno (`VAR=valor`), opciones tipo `--token=…`, URLs con credenciales o
    comandos que `assess_command` bloquea. Esquema estricto: clave desconocida = rechazo.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

MAX_BYTES = 32 * 1024
MAX_RECIPES = 20
NAME_RE = re.compile(r"^(?:run|verify)(?::[a-z0-9][a-z0-9_-]{0,31})?$|^[a-z0-9][a-z0-9_-]{0,31}$")
KEYS = frozenset({"name", "command", "port", "description"})
_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SECRET_OPT = re.compile(r"^--?[\w-]*(token|secret|password|passwd|api[-_]?key|apikey|credential)[\w-]*(=|$)", re.I)
_URL_CRED = re.compile(r"[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@", re.I)
_STATE = "recipe_approvals.json"


class RecipeError(ValueError):
    pass


def _read_json(p: Path) -> dict:
    if p.is_symlink():
        raise RecipeError("los enlaces simbólicos no se admiten")
    if p.stat().st_size > MAX_BYTES:
        raise RecipeError("recipes.json demasiado grande")
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise RecipeError(f"recipes.json no es JSON válido: {exc}") from exc
    if not isinstance(d, dict) or not isinstance(d.get("recipes"), list):
        raise RecipeError("recipes.json necesita una lista «recipes»")
    return d


def check_command(command: str) -> list[str]:
    """Motivos por los que un comando NO puede ser receta (vacío = válido). Sin secretos y sin lo que el sandbox ya bloquea."""
    from app.execution.commands import assess_command, parse_command
    from app.execution.tools import ToolError
    try:
        argv = parse_command(command)
    except ToolError as exc:
        return [str(exc)]
    motivos: list[str] = []
    for a in argv:
        if _ENV_ASSIGN.match(a):
            motivos.append("asignaciones de entorno (VAR=valor): una receta no lleva variables ni secretos")
        elif _SECRET_OPT.match(a):
            motivos.append("opción con aspecto de secreto (--token, --password…)")
        elif _URL_CRED.search(a):
            motivos.append("URL con credenciales")
    motivos += [f"bloqueado: {x}" for x in assess_command(argv)["blocked"]]
    return list(dict.fromkeys(motivos))


def fingerprint(name: str, command: str, port) -> str:
    base = json.dumps([name, " ".join(command.split()), port], ensure_ascii=False)
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:16]


def _recipe(name: str, command: str, port, source: str, desc: str = "") -> dict:
    return {"name": name, "command": " ".join(command.split())[:1000], "port": port, "description": desc[:200], "source": source,
            "fingerprint": fingerprint(name, command, port), "problems": check_command(command)}


def load(root: Path) -> dict:
    """{recipes: [...], errors: [...]}. Una fuente rota se informa y no tumba las demás; nada se ejecuta."""
    root = Path(root)
    out: list[dict] = []
    errors: list[dict] = []
    p = root / ".andromeda" / "recipes.json"
    if p.is_file() or p.is_symlink():
        try:
            for i, r in enumerate(_read_json(p)["recipes"][:MAX_RECIPES]):
                if not isinstance(r, dict):
                    raise RecipeError(f"receta {i}: debe ser un objeto")
                extra = set(r) - KEYS
                if extra:
                    raise RecipeError(f"receta {i}: claves no admitidas ({', '.join(sorted(map(str, extra))[:3])})")
                name, cmd, port = str(r.get("name") or "").strip(), str(r.get("command") or "").strip(), r.get("port")
                if not NAME_RE.match(name) or not cmd:
                    raise RecipeError(f"receta {i}: «name» (run, verify, run:<x>…) y «command» son obligatorios")
                if port is not None and (not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535):
                    raise RecipeError(f"receta {name}: «port» debe ser un entero 1-65535")
                if any(x["name"] == name for x in out):
                    raise RecipeError(f"receta repetida: {name}")
                out.append(_recipe(name, cmd, port, "recipes.json", str(r.get("description") or "")))
        except RecipeError as exc:
            errors.append({"source": "recipes.json", "error": str(exc)})
            out = []
    try:
        from app.code import launch
        for i, c in enumerate(launch.load(root)):
            nombre = "run" if i == 0 and not any(x["name"] == "run" for x in out) else f"run:{re.sub(r'[^a-z0-9_-]', '-', c['name'].lower())[:31]}"
            if not any(x["name"] == nombre for x in out):
                out.append(_recipe(nombre, c["command"], c["port"], "launch.json"))
    except Exception as exc:                                          # noqa: BLE001 — LaunchError u otro: se informa, no se adivina
        if str(exc):
            errors.append({"source": "launch.json", "error": str(exc)[:200]})
    if not any(x["name"] == "verify" for x in out):
        for f in ("ANDROMEDA.md", "AGENTS.md"):
            fp = root / f
            if fp.is_file() and not fp.is_symlink():
                try:
                    from app.workspace.instructions import _extract_verify
                    v, _ = _extract_verify(fp.read_text(encoding="utf-8")[:64_000])
                except (OSError, UnicodeDecodeError):
                    v = None
                if v:
                    out.append(_recipe("verify", v, None, f))
                    break
    return {"recipes": out[:MAX_RECIPES], "errors": errors}


# ── aprobación (fuera del repositorio) ──────────────────────────────────────
def _key(root: Path) -> str:
    return os.path.normcase(str(Path(root).resolve()))


def _state(data_dir: Path) -> dict:
    try:
        d = json.loads((Path(data_dir) / _STATE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data_dir: Path, st: dict) -> None:
    from app.platform_support.fsutil import atomic_write_text
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    atomic_write_text(Path(data_dir) / _STATE, json.dumps(st, ensure_ascii=False, indent=1))


def status_of(recipe: dict, root: Path, data_dir: Path) -> str:
    """invalid | approved | changed | new."""
    if recipe["problems"]:
        return "invalid"
    prev = _state(data_dir).get(_key(root), {}).get(recipe["name"])
    if prev is None:
        return "new"
    return "approved" if prev == recipe["fingerprint"] else "changed"


def listing(root: Path, data_dir: Path) -> dict:
    d = load(root)
    return {"recipes": [{**r, "status": status_of(r, root, data_dir)} for r in d["recipes"]], "errors": d["errors"]}


def approve(root: Path, data_dir: Path, name: str, fingerprint_seen: str) -> dict:
    """La persona aprueba LO QUE VIO: si la receta cambió entre que la vio y aprobó, no se aprueba (carrera segura)."""
    r = next((x for x in load(root)["recipes"] if x["name"] == name), None)
    if r is None:
        raise RecipeError("no existe esa receta")
    if r["problems"]:
        raise RecipeError("receta no válida: " + "; ".join(r["problems"]))
    if r["fingerprint"] != fingerprint_seen:
        raise RecipeError("la receta cambió desde que la viste: revísala de nuevo")
    st = _state(data_dir)
    st.setdefault(_key(root), {})[name] = r["fingerprint"]
    _save(data_dir, st)
    return {**r, "status": "approved"}


def revoke(root: Path, data_dir: Path, name: str) -> bool:
    st = _state(data_dir)
    if st.get(_key(root), {}).pop(name, None) is None:
        return False
    _save(data_dir, st)
    return True


def run_plan(root: Path, data_dir: Path, name: str) -> dict:
    """Qué ofrecer al agente para `/run` o `/verify`. Solo recetas APROBADAS y sin cambios. El texto NO concede permisos."""
    r = next((x for x in listing(root, data_dir)["recipes"] if x["name"] == name), None)
    if r is None:
        raise RecipeError("no hay receta con ese nombre")
    if r["status"] != "approved":
        raise RecipeError({"new": "receta sin aprobar", "changed": "la receta cambió: hay que reaprobarla", "invalid": "receta no válida"}[r["status"]])
    background = name.startswith("run")
    extra = ""
    if background:
        extra = " (background: true" + (", port: " + str(r["port"]) if r["port"] else "") + ")"
    prompt = (f"Usa la receta del proyecto «{name}»: ejecuta con run_command{extra} "
              f"exactamente este comando y no otro: {r['command']}\n"
              "Esto solo indica QUÉ comando usar: sigue pidiendo mi aprobación por comando y no amplía ningún permiso.")
    return {"name": name, "command": r["command"], "port": r["port"], "background": background, "fingerprint": r["fingerprint"], "prompt": prompt}
