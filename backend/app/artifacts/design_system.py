"""design_system.py — ART2-016: sistema de diseño compartido por proyecto (tokens, logos y fuentes locales).

Una entidad por proyecto en `<datos>/projects/<id>/design_system.json` (sin tocar `project.json`). Precedencia: PETICIÓN > SISTEMA > DEFECTO.
Reutiliza los `tokens` CSS de `kinds/design.py` (mismas reglas de nombre y valor) y el `theme` de las presentaciones.
Todo es no confiable: se RECHAZA lo que no encaja (nada de url() externas, @import, fuentes remotas); nunca se descarga nada.
"""
from __future__ import annotations

import json
import re
import threading
import time

from app.artifacts.kinds import design as _design
from app.environments.color import hex6
from app.environments.design_system import LOGO as _LOGO
from app.environments.design_system import MAX_LOGO_BYTES

SCHEMA = 1
MAX_TOKENS, MAX_LOGOS, MAX_FONTS = 60, 8, 6
MAX_CSS = 100_000
DEFAULT_TOKENS = {"--primary": "#3b5bdb", "--background": "#ffffff", "--text": "#1f2937"}
_FAMILY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,39}$")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,39}$")
_ROLES = ("heading", "body", "mono")
_lock = threading.RLock()


class DesignSystemError(ValueError):
    pass


def validate(ds) -> dict:
    """Valida y devuelve un sistema normalizado. Rechaza (no «arregla») lo que no sea válido."""
    if not isinstance(ds, dict):
        raise DesignSystemError("el sistema de diseño es un objeto {tokens, logos, fonts}")
    toks = ds.get("tokens", {})
    if not isinstance(toks, dict) or len(toks) > MAX_TOKENS:
        raise DesignSystemError(f"«tokens» es un objeto de como mucho {MAX_TOKENS} entradas")
    for k, v in toks.items():
        if not _design._TOKEN_K.match(str(k)) or not _design._TOKEN_V.match(str(v)):          # noqa: SLF001
            raise DesignSystemError(f"token «{str(k)[:40]}» no válido (nombre --así y valor simple)")
        low = str(v).lower()
        if "url(" in low or "@import" in low or "expression" in low or "javascript:" in low:
            raise DesignSystemError(f"token «{k}»: valor no permitido")
    logos = ds.get("logos", [])
    if not isinstance(logos, list) or len(logos) > MAX_LOGOS:
        raise DesignSystemError(f"«logos»: lista de como mucho {MAX_LOGOS}")
    seen = set()
    for lg in logos:
        if not isinstance(lg, dict) or not _NAME.match(str(lg.get("name", ""))) or lg["name"] in seen:
            raise DesignSystemError("cada logo necesita un «name» único y simple")
        seen.add(lg["name"])
        d = lg.get("data")
        if not isinstance(d, str) or not _LOGO.match(d) or len(d) > MAX_LOGO_BYTES * 4 // 3 + 64:
            raise DesignSystemError(f"logo «{lg['name']}»: solo data:image png/jpeg/webp incrustado de ≤ {MAX_LOGO_BYTES // 1000} KB (sin SVG ni URL)")
    fonts = ds.get("fonts", [])
    if not isinstance(fonts, list) or len(fonts) > MAX_FONTS:
        raise DesignSystemError(f"«fonts»: lista de como mucho {MAX_FONTS}")
    for f in fonts:
        if not isinstance(f, dict) or f.get("role") not in _ROLES or not _FAMILY.match(str(f.get("family", ""))):
            raise DesignSystemError("cada fuente: {role: heading|body|mono, family: nombre de una fuente LOCAL (sin URL)}")
    return {"tokens": {str(k): str(v) for k, v in toks.items()}, "logos": [dict(l) for l in logos], "fonts": [dict(f) for f in fonts]}


def resolve(request: dict | None, system: dict | None, default: dict | None = None) -> dict:
    """Precedencia por token: petición > sistema > defecto."""
    out = dict(DEFAULT_TOKENS if default is None else default)
    out.update((system or {}).get("tokens") or {})
    out.update(request or {})
    return out


def theme_of(tokens: dict) -> dict:
    """Tokens → `theme` de presentación (solo colores #rrggbb válidos)."""
    m = {"primary": "--primary", "background": "--background", "text": "--text"}
    th = {}
    for k, t in m.items():
        c = hex6(tokens.get(t, "")) if t in tokens else None
        if c:
            th[k] = c
    return th


def import_css(text: str) -> dict:
    """Importación asistida: extrae `--nombre: valor` de un CSS/tema. NO ejecuta ni descarga nada; lo no válido se informa en `rejected`."""
    if not isinstance(text, str) or len(text) > MAX_CSS:
        raise DesignSystemError(f"el CSS pesa más de {MAX_CSS // 1000} KB o no es texto")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    tokens, rejected = {}, []
    for m in re.finditer(r"(--[A-Za-z0-9-]{1,40})\s*:\s*([^;}{]+)", text):
        k, v = m.group(1).lower(), m.group(2).strip()
        c = hex6(v)
        v = c or v
        low = v.lower()
        if "url(" in low or "@import" in low or "expression" in low or not _design._TOKEN_V.match(v):                     # noqa: SLF001
            rejected.append(k)
        elif len(tokens) < MAX_TOKENS:
            tokens[k] = v
    fonts = []
    fm = re.search(r"font-family\s*:\s*([^;}{]+)", text)
    if fm:
        first = fm.group(1).split(",")[0].strip().strip("'\"")
        if _FAMILY.match(first):
            fonts.append({"role": "body", "family": first})
    return {"tokens": tokens, "fonts": fonts, "rejected": sorted(set(rejected))}


def guide_file(data_dir, pid: str):
    """`DESIGN.md` del proyecto, a la par de sus tokens."""
    return DesignSystemStore(data_dir)._file(pid).with_name("DESIGN.md")          # noqa: SLF001


class DesignSystemStore:
    def __init__(self, data_dir):
        from pathlib import Path
        self.root = Path(data_dir) / "projects"

    def _file(self, pid: str):
        from app.memory.projects import _ID_OK
        if not pid or not _ID_OK.match(str(pid)):
            raise DesignSystemError("id de proyecto no válido")
        return self.root / pid / "design_system.json"

    def get(self, pid: str) -> dict:
        f = self._file(pid)
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            return {**validate(d), "revision": int(d.get("revision", 1)), "updated": d.get("updated")}
        except (OSError, ValueError):
            return {"tokens": {}, "logos": [], "fonts": [], "revision": 0, "updated": None}

    def put(self, pid: str, ds: dict, revision: int | None = None, *, guide: bool = True) -> dict:
        """Guarda con control optimista (`revision` = la que leíste; 0 = aún no existe). Si el proyecto tiene `DESIGN.md`, sus valores se ponen al día."""
        clean = validate(ds)
        from app.data.version_store import atomic_write
        with _lock:
            cur = self.get(pid)
            if revision is not None and revision != cur["revision"]:
                raise DesignSystemError(f"conflicto: la revisión actual es {cur['revision']}")
            row = {"schema": SCHEMA, **clean, "revision": cur["revision"] + 1, "updated": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
            atomic_write(self._file(pid), json.dumps(row, ensure_ascii=False).encode("utf-8"))
            guia = self._file(pid).with_name("DESIGN.md")
            if guide and guia.is_file():
                from app.environments.design_system_guard import retoken
                viejo = guia.read_text(encoding="utf-8", errors="replace")
                nuevo = retoken(viejo, {k.removeprefix("--"): v for k, v in clean["tokens"].items()}, {f["role"]: f["family"] for f in clean["fonts"]})
                if nuevo != viejo:
                    atomic_write(guia, nuevo.encode("utf-8"))
            return row


def ops_for(art: dict, tokens: dict) -> tuple[list[dict], str | None]:
    """Operaciones de parche para aplicar los tokens a un artefacto, o (`[]`, motivo) si ese tipo aún no admite tema."""
    t = art["type"]
    if t == "slides":
        th = theme_of(tokens)
        return ([{"op": "add", "path": "/theme", "value": {**(art["content"].get("theme") or {}), **th}}] if th else []), (None if th else "sin colores válidos")
    if t == "design":
        cur = art["content"].get("tokens") or {}
        ops = [{"op": "add", "path": f"/tokens/{k}", "value": v} for k, v in tokens.items() if cur.get(k) != v]
        if len(cur) + sum(1 for k in tokens if k not in cur) > MAX_TOKENS:
            return [], "demasiados tokens"
        return ops, None
    if t == "docs":                                               # ART2-016: DOC_SPEC admite `theme`
        th = theme_of(tokens)
        return ([{"op": "add", "path": "/theme", "value": {**(art["content"].get("theme") or {}), **th}}] if th else []), (None if th else "sin colores válidos")
    return [], f"el tipo «{t}» no usa sistema de diseño"


def apply(store, aid: str, tokens: dict, *, actor: str = "agent") -> dict:
    """Aplica los tokens a un artefacto (parche normal con revisión base). Devuelve {applied, skipped, revision}."""
    art = store.get(aid)
    ops, why = ops_for(art, tokens)
    if not ops:
        return {"id": aid, "applied": False, "skipped": why or "sin cambios", "revision": art["revision"]}
    new = store.patch(aid, art["revision"], ops, actor=actor)
    return {"id": aid, "applied": True, "skipped": None, "revision": new["revision"]}


def check_output(art: dict, tokens: dict) -> list[dict]:
    """«Comprueba su salida contra él»: discrepancias entre el artefacto y los tokens del sistema (solo informa)."""
    out = []
    if art["type"] in ("slides", "docs"):
        th, want = art["content"].get("theme") or {}, theme_of(tokens)
        for k, v in want.items():
            if str(th.get(k, "")).lower() != v:
                out.append({"where": f"/theme/{k}", "expected": v, "found": th.get(k)})
    elif art["type"] == "design":
        cur = art["content"].get("tokens") or {}
        for k, v in tokens.items():
            if k in cur and cur[k] != v:
                out.append({"where": f"/tokens/{k}", "expected": v, "found": cur[k]})
    return out
