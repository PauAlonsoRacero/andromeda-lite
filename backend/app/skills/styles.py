"""Estilos de respuesta (1.3): como los «estilos» de Claude y las «personalidades» de ChatGPT.

Cada estilo es una directiva corta que va tras los avisos y antes de la skill, la memoria y los datos.
`normal` no añade NADA (0 tokens). `concise` además recorta lo que el modelo genera: menos tokens de salida.
"""
from __future__ import annotations

import re
from pathlib import Path

MAX_CUSTOM = 600
FILE_MAX_BYTES = 8 * 1024          # CC-16: un estilo en archivo es texto breve, no un manual
FILE_MAX_DIRECTIVE = 1200
FILE_MAX_COUNT = 50
_SLUG = re.compile(r"[^a-z0-9]+")
_FRONT = re.compile(r"\A\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n?", re.S)

# 20.5 — pautas breves de formato (APAGADAS por defecto: ANDROMEDA_FORMAT_GUIDE=1). Hipótesis: mejoran la lectura sin subir tokens;
# hay que medirlo con el banco (tokens de salida y éxito) antes de activarlas. ~60 tokens fijos si se activan.
FORMAT_GUIDE = ("Formatting: conversational answers in plain prose. Use lists or tables only for comparisons or sequences. "
                "No headings in short answers. Do not restate the question. Math in $...$ or $$...$$.")


def format_guide_on() -> bool:
    import os
    return os.environ.get("ANDROMEDA_FORMAT_GUIDE", "").strip().lower() in ("1", "true", "yes", "on")

STYLES: dict[str, str] = {
    "normal": "",
    "concise": ("Response style: concise. Answer first, in as few words as the question allows. No preamble, no recap, "
                "no closing offers. Use a list or code block only when the content really is one."),
    "explanatory": ("Response style: explanatory. Teach: explain the why before the how, define terms the first time, "
                    "use one concrete example, and end with the key takeaway in one line."),
    "formal": ("Response style: formal and professional. Precise wording, complete sentences, neutral tone, "
               "no slang, no emoji, no exclamation marks."),
    "friendly": ("Response style: warm and conversational. Natural, relaxed tone, like a knowledgeable friend. "
                 "Stay accurate and to the point; no filler enthusiasm."),
    "tutor": ("Response style: tutor. Do not just hand over the final answer to exercises: guide in small steps, "
              "ask one short question at a time to check understanding, give a hint before the solution, and only "
              "reveal the full solution if the user asks for it or is stuck after two hints."),
}

STYLE_IDS = tuple(STYLES) + ("custom",)


def style_directive(style_id: str | None, custom: str | None = None, project_dir: Path | None = None) -> str:
    """Directiva del estilo, o '' si es normal/desconocido. `custom` usa el texto del usuario (recortado).
    Con ANDROMEDA_FORMAT_GUIDE=1 se añaden las pautas de formato (20.5); por defecto no se añade nada."""
    base = _style_only(style_id, custom, project_dir)
    if format_guide_on():
        return (base + "\n" + FORMAT_GUIDE).strip()
    return base


def _style_only(style_id: str | None, custom: str | None = None, project_dir: Path | None = None) -> str:
    sid = (style_id or "normal").strip().lower()
    if sid.startswith("file-"):                       # CC-16: estilo en archivo (usuario o proyecto), validado y sin autoridad
        try:
            return next((x["directive"] for x in list_file_styles(project_dir=project_dir) if x["id"] == sid and x["ok"]), "")
        except Exception:                             # noqa: BLE001 — un estilo roto nunca rompe la respuesta
            return ""
    if sid == "custom":
        texto = " ".join((custom or "").split())[:MAX_CUSTOM]
        return f"Response style (set by the user): {texto}" if texto else ""
    if sid in STYLES:
        return STYLES[sid]
    if sid.startswith("plug-"):                       # ECO-07: estilo de un plugin, solo si el usuario lo aprobó
        try:
            from app.platform_support import paths
            from app.skills import compat
            return compat.approved_styles(paths.data_dir()).get(sid, "")
        except Exception:                             # noqa: BLE001 — un estilo roto nunca rompe la respuesta
            return ""
    return ""


# ── CC-16: estilos como archivos versionados (usuario y proyecto) ───────────────────────────────────────────────────────────
# `<datos>/styles/*.md` (usuario) y `<proyecto>/.andromeda/styles/*.md` (proyecto). Un único estilo activo: el elegido por la
# persona en el selector (id `file-user-<x>` / `file-project-<x>`); un repositorio NO puede activar el suyo. El archivo es texto de
# terceros: se valida, y si cualquier línea pide saltarse permisos/reglas, da órdenes ocultas o pretende conceder algo, el ESTILO
# ENTERO se ignora (no se «limpia» a medias) y se muestra con su motivo. Un estilo cambia el tono y el formato; nunca concede nada.
def _front(text: str) -> tuple[dict, str]:
    m = _FRONT.match(text)
    if not m:
        return {}, text
    meta: dict = {}
    for ln in m.group(1).splitlines():
        k, _, v = ln.partition(":")
        if k.strip() in ("name", "description") and v.strip():
            meta[k.strip()] = v.strip().strip("\"'")[:120]
    return meta, text[m.end():]


def parse_style_file(text: str) -> dict:
    """{ok, name, description, directive, ignored[{line,reason}], error}. Rechaza (ok False) si algo no es de fiar."""
    from app.security import plain_rules
    from app.security.untrusted_text import split_clean
    if len(text.encode("utf-8", "replace")) > FILE_MAX_BYTES:
        return {"ok": False, "error": "too_big", "ignored": []}
    meta, cuerpo = _front(text)
    lineas, ignored = split_clean(cuerpo)
    for ln in lineas:                                 # una regla «permitir» en lenguaje llano (NEW-43) tampoco es un estilo
        t = ln.strip().lstrip("-*• ").strip()
        if t and len(t) <= 400:
            c = plain_rules.compile_rule(t)
            if c.ok and c.rule.get("action") == "allow":
                ignored.append({"line": t[:200], "reason": "grants_permission"})
    if ignored:
        return {"ok": False, "error": "unsafe", "ignored": ignored[:10], **{k: meta.get(k, "") for k in ("name", "description")}}
    directive = " ".join("\n".join(lineas).split())
    if not directive:
        return {"ok": False, "error": "empty", "ignored": []}
    if len(directive) > FILE_MAX_DIRECTIVE:
        return {"ok": False, "error": "too_long", "ignored": []}
    return {"ok": True, "name": meta.get("name", ""), "description": meta.get("description", ""),
            "directive": f"Response style (from a style file): {directive}", "ignored": [], "error": ""}


def _scan_dir(d: Path, scope: str) -> list[dict]:
    out: list[dict] = []
    try:
        files = sorted(p for p in d.glob("*.md") if p.is_file() and not p.is_symlink()) if d.is_dir() else []
    except OSError:
        return out
    for f in files[:FILE_MAX_COUNT]:
        slug = _SLUG.sub("-", f.stem.lower()).strip("-")[:40]
        if not slug:
            continue
        try:
            if f.stat().st_size > FILE_MAX_BYTES:
                r = {"ok": False, "error": "too_big", "ignored": []}
            else:
                r = parse_style_file(f.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            r = {"ok": False, "error": "unreadable", "ignored": []}
        out.append({"id": f"file-{scope}-{slug}", "scope": scope, "file": f.name, "name": r.get("name") or f.stem, **r})
    return out


def list_file_styles(project_dir: Path | None = None, user_dir: Path | None = None) -> list[dict]:
    """Estilos en archivo, válidos y rechazados (con motivo). Cada uno lleva su `id` para el selector."""
    if user_dir is None:
        from app.platform_support import paths
        user_dir = paths.data_dir() / "styles"
    res = _scan_dir(Path(user_dir), "user")
    if project_dir is not None:
        res += _scan_dir(Path(project_dir) / ".andromeda" / "styles", "project")
    return res
