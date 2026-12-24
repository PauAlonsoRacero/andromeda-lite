"""drafts.py — skills creadas desde una conversación y skills sugeridas (Fase 4.4).

Principios (maestro 1.2 §4.4): NUNCA se guarda ni se activa nada sin aprobación explícita del usuario; el borrador es editable;
las validaciones son mecánicas (no un modelo opinando). Motivo: las skills autogeneradas sin revisión humana empeoraron resultados.
El borrador se deduce SOLO de lo que consta en el registro de eventos (herramientas realmente usadas) y de lo que escribe el usuario;
no se inventa contenido. Las sugerencias usan BM25 sobre el cuerpo completo (los embeddings locales NO están verificados aquí).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from app.skills import spec

SECTIONS = ("Cuándo usar", "Procedimiento", "Errores comunes", "Verificación")
MAX_BODY = 8000
ORIGIN_KEY, AUTO_KEY = "andromeda-origin", "andromeda-auto"
ORIGIN_VALUE = "conversation"
MAX_SUGGESTIONS = 3

_SECRETS = [
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"), "clave tipo sk-…"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "clave de acceso de AWS"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "token de GitHub"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), "token de Slack"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "clave privada"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{20,}"), "cabecera Bearer con token"),
    (re.compile(r"(?i)\b(password|passwd|contraseña|secret|api[_-]?key|token)\s*[:=]\s*[^\s`'\"]{6,}"), "credencial escrita en claro"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"), "JWT"),
]
_URL = re.compile(r"\b[a-z][a-z0-9+.\-]*://\S+", re.I)
_ABS_UNIX = re.compile(r"(?<![\w./~\-:])/(?:home|Users|root|etc|var|tmp|opt|usr|mnt|private|srv)/[^\s`'\")]*")
_ABS_WIN = re.compile(r"(?<![\w])[A-Za-z]:[\\/][^\s`'\")]*")
_ABS_HOME = re.compile(r"(?<![\w])~/[^\s`'\")]+")
_TOOLISH = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")             # snake_case sin puntos ni barras: lo que parece una herramienta


# Herramientas integradas, con todas las familias activadas y también las que solo se registran si está su programa o biblioteca:
# una skill que las nombra es válida aunque en este equipo falten. Lista escrita para no cargar el agente al validar una skill;
# `test_la_lista_de_herramientas_coincide_con_el_registro` falla si se queda atrás.
TOOL_NAMES = frozenset("""
    artifact_check artifact_create artifact_export artifact_patch artifact_read artifact_templates buscar_en_documentos cli
    command_output command_stop context_stats copy create_document create_presentation current_time delete edit_document
    edit_file edit_memory env_create_blueprint env_inspect env_patch_section env_visual_check fetch_url find_files find_symbol
    grafo_proyecto grep_en_documentos leer_documento list_dir memory_create memory_edit memory_forget memory_read memory_replace
    memory_search memory_view memory_write move query_data read_doc_chunk read_document read_file read_symbol read_tool_result
    run_analysis run_command search_chats search_docs search_files update_plan web_search write_file
""".split())


def known_tool_names() -> set[str]:
    return set(TOOL_NAMES)


def validate_draft(name: str, description: str, body: str, tools: set[str] | None = None) -> list[str]:
    """Problemas encontrados (lista vacía = válido). Mecánico: no opina sobre la calidad, solo sobre lo comprobable."""
    p: list[str] = []
    slug = spec.slugify(name or "")
    if not slug or slug != (name or "").strip():
        p.append(f"nombre no válido: usa minúsculas, números y guiones (por ejemplo «{slug or 'mi-skill'}»)")
    desc = " ".join((description or "").split())
    if not desc:
        p.append("falta la descripción: es lo que decide cuándo se usa")
    elif len(desc) > spec.MAX_DESC:
        p.append(f"la descripción supera {spec.MAX_DESC} caracteres")
    body = body or ""
    if len(body) > MAX_BODY:
        p.append(f"el cuerpo supera {MAX_BODY} caracteres ({len(body)})")
    for pat, what in _SECRETS:
        if pat.search(body) or pat.search(desc):
            p.append(f"parece contener un secreto ({what}): quítalo; una skill se puede compartir")
    texto = _URL.sub(" ", body + "\n" + desc)
    for pat in (_ABS_UNIX, _ABS_WIN, _ABS_HOME):
        m = pat.search(texto)
        if m:
            p.append(f"ruta absoluta o de tu equipo ({m.group(0)[:60]}): usa rutas relativas al proyecto")
            break
    for s in SECTIONS:
        m = re.search(rf"(?im)^#{{2,3}}\s*{re.escape(s)}\s*$", body)
        if not m:
            p.append(f"falta la sección «## {s}»")
            continue
        resto = body[m.end():]
        sig = re.search(r"(?m)^#{1,3}\s", resto)
        contenido = (resto[:sig.start()] if sig else resto).strip()
        if re.fullmatch(r"\((?:describe|escribe)[^\n]*\)", contenido):
            p.append(f"la sección «{s}» sigue con el texto de ejemplo: complétala"
                     + (" (la Verificación es obligatoria)" if s == "Verificación" else ""))
        elif not contenido:
            p.append(f"la sección «{s}» está vacía" + (" (la Verificación es obligatoria)" if s == "Verificación" else ""))
    if tools is not None:
        quoted = set(re.findall(r"`([^`\n]{2,60})`", body))
        for q in sorted(quoted):
            if _TOOLISH.match(q) and q not in tools:
                p.append(f"menciona la herramienta `{q}`, que no existe aquí")
    return p


def draft_from_events(events: list[dict], title: str = "", first_request: str = "") -> dict:
    """Borrador con lo que consta: pasos del plan (último todo_update) y herramientas realmente usadas, en orden. Lo demás lo escribe el usuario."""
    plan: list[str] = []
    used: list[str] = []
    for e in events:
        p = e.get("payload") or {}
        if e["type"] == "todo_update":
            plan = [str(s.get("text")) for s in (p.get("steps") or []) if s.get("text")]
        elif e["type"] == "tool_call_finished" and p.get("ok") and p.get("name") and p["name"] not in ("update_plan",) and p["name"] not in used:
            used.append(p["name"])
    name = spec.slugify(title) or "skill-desde-conversacion"
    proc = "\n".join(f"{i}. {t}" for i, t in enumerate(plan, 1)) or "1. (describe aquí los pasos)"
    herr = ("\nHerramientas que se usaron: " + ", ".join(f"`{u}`" for u in used)) if used else ""
    req = " ".join(first_request.split())[:300]
    body = (f"## Cuándo usar\n{req or '(describe en qué situaciones aplica)'}\n\n"
            f"## Procedimiento\n{proc}{herr}\n\n"
            "## Errores comunes\n(escribe aquí lo que salió mal o conviene evitar)\n\n"
            "## Verificación\n(escribe cómo comprobar que el resultado es correcto)\n")
    return {"name": name, "description": (req or "Describe cuándo debe usarse esta skill.")[:300], "body": body, "origin": ORIGIN_VALUE,
            "editable": True, "saved": False, "note": "Borrador: revísalo y complétalo. Nada se guarda hasta que lo apruebes."}


def save_approved(reg, name: str, description: str, body: str, approved, tools: set[str] | None = None, origin: str = ORIGIN_VALUE):
    """Único camino de guardado. `approved` debe ser exactamente True (lo envía la interfaz tras revisar el borrador).
    `origin`: «conversation» (Fase 4.4) o «runs» (NEW-01, varias ejecuciones; lo guarda `skills/trial.py`)."""
    if approved is not True:
        raise PermissionError("las skills creadas desde una conversación solo se guardan tras la aprobación explícita del usuario")
    problems = validate_draft(name, description, body, tools)
    if problems:
        raise ValueError("; ".join(problems))
    return reg.save_user_skill(skill_id=name, name=name, description=description, body=body, triggers="",
                               extra_meta={ORIGIN_KEY: origin, AUTO_KEY: "false"})


# ── sugeridas ────────────────────────────────────────────────────────────────
class SuggestPrefs:
    """Descartadas (por conversación) y «no volver a sugerir» (global). Local, en el directorio de datos."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, d: dict) -> None:
        from app.platform_support.fsutil import atomic_write_json  # CORE-04
        atomic_write_json(self.path, d, ensure_ascii=False)

    def dismiss(self, skill_id: str, conv: str = "", never: bool = False) -> None:
        d = self._load()
        if never:
            d["never"] = sorted(set(d.get("never", [])) | {skill_id})
        else:
            dm = d.setdefault("dismissed", {})
            dm[conv] = sorted(set(dm.get(conv, [])) | {skill_id})
        self._save(d)

    def blocked(self, conv: str) -> set[str]:
        d = self._load()
        return set(d.get("never", [])) | set(d.get("dismissed", {}).get(conv, []))


def suggest(skills: dict, text: str, *, file_types=(), mcp=(), blocked: set[str] = frozenset(), k: int = MAX_SUGGESTIONS) -> list[dict]:
    """0–3 sugerencias con motivo. NUNCA activa nada. BM25 sobre el cuerpo completo; umbral conservador (mejor callar que molestar)."""
    from app.rag.bm25 import BM25Index, _normalize
    from app.skills.loader import _STOPWORDS
    query = " ".join([text or "", *[f".{t.lstrip('.')}" for t in file_types], *mcp])
    terms = [w for w in _normalize(query) if w not in _STOPWORDS and len(w) > 2]
    if len(set(terms)) < 2 or not skills:
        return []
    idx = BM25Index(Path("/nonexistent/.skills_suggest.json"), persist=False)
    idx.chunks, idx.df = [], idx.df.__class__()
    for sid, sk in skills.items():
        if sid in blocked:
            continue
        idx.add_document(sid, f"{sk.name} {sk.description} {sk.description} {sk.triggers} {sk.body}", meta={"name": sk.name})
    best: dict[str, dict] = {}
    for h in idx.query(" ".join(terms), k=max(k, 3) * 4):
        if h["doc_id"] not in best or h["score"] > best[h["doc_id"]]["score"]:
            best[h["doc_id"]] = h
    out = []
    qset = set(terms)
    for sid, h in sorted(best.items(), key=lambda kv: -kv[1]["score"]):
        sk = skills[sid]
        sk_terms = set(_normalize(f"{sk.name} {sk.description} {sk.triggers} {sk.body}"))
        shared = sorted(qset & sk_terms, key=lambda w: (-len(w), w))
        if len(shared) < 2:                                 # al menos dos términos con contenido en común
            continue
        out.append({"id": sid, "name": sk.name, "reason": "Coincide con: " + ", ".join(shared[:4]), "score": round(float(h["score"]), 3)})
        if len(out) >= k:
            break
    return out
