"""instructions.py — instrucciones de proyecto y reglas con alcance (§4.5).

  ANDROMEDA.md en la raíz del proyecto (y uno de usuario global). Si falta: AGENTS.md; después
  CLAUDE.md / GEMINI.md solo si el usuario lo activa.
  .andromeda/rules/*.md con frontmatter `paths: ["src/**/*.py"]` → solo se cargan al tocar archivos
  que coinciden.
Solo en carpetas de confianza (§4.4): hasta confiar NO se lee nada del proyecto. Las instrucciones
van a la capa ③ con tope duro y se reinyectan tras compactar.
"""
from __future__ import annotations

import fnmatch
import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from app.security.workspace_trust import TrustStore

MAX_CHARS = 4000                     # tope combinado propuesto (§4.5)
PRIMARY = "ANDROMEDA.md"
FALLBACK = ("AGENTS.md",)
OPTIONAL = ("CLAUDE.md", "GEMINI.md")
_FM_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)

INIT_PROMPT = ("Explora este proyecto con las herramientas de lectura (estructura, README, archivos de configuración, "
               "pruebas) y propón un ANDROMEDA.md inicial, breve (menos de 40 líneas): qué es el proyecto, cómo se "
               "ejecuta y se prueba, convenciones, y 'haz siempre / nunca' que ya se vean en el código. Si hay un "
               "comando de pruebas, añádelo como `verify: <comando>` en la primera línea del archivo. No inventes nada "
               "que no hayas visto. Entrega solo el texto del archivo; el usuario lo editará y aprobará.")


@dataclass
class Rule:
    name: str
    paths: list[str]
    body: str


@dataclass
class InstructionSet:
    text: str = ""
    sources: list[str] = field(default_factory=list)
    truncated: bool = False
    trusted: bool = True
    warning: str = ""
    verify: str | None = None
    rules: list[Rule] = field(default_factory=list)
    # PMN-008: contrato. `dropped_critical` = restricciones críticas del texto recortado que NO caben ni en la reserva
    # (hay que acortar); `kept_critical` = las que se conservaron al recortar; `sha` = huella del texto efectivo.
    kept_critical: list[str] = field(default_factory=list)
    dropped_critical: list[str] = field(default_factory=list)
    needs_shortening: bool = False
    sha: str = ""

    def rules_for(self, touched: list[str]) -> list[Rule]:
        """Reglas con alcance que coinciden con los archivos que el modelo toca."""
        norm = [t.replace("\\", "/") for t in touched]
        globs = {r.name: [v for g in r.paths for v in (g, g.replace("**/", ""))] for r in self.rules}       # `src/**/*.py` también es `src/a.py`
        return [r for r in self.rules if not r.paths or any(fnmatch.fnmatch(t, g) for t in norm for g in globs[r.name])]


def _read(p: Path) -> str | None:
    try:
        return p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def parse_frontmatter(text: str) -> tuple[dict, str]:
    m = _FM_RE.match(text)
    if not m:
        return {}, text
    meta: dict = {}
    clave = None
    for ln in m.group(1).splitlines():
        if re.match(r"^\s*-\s+", ln) and clave:
            meta.setdefault(clave, []).append(re.sub(r"^\s*-\s+", "", ln).strip().strip("\"'"))
            continue
        kv = re.match(r"^([\w-]+)\s*:\s*(.*)$", ln)
        if not kv:
            continue
        clave, val = kv.group(1), kv.group(2).strip()
        if val.startswith("["):
            meta[clave] = [x.strip().strip("\"'") for x in val.strip("[]").split(",") if x.strip()]
        elif val:
            meta[clave] = val.strip("\"'")
        else:
            meta[clave] = []
    return meta, m.group(2)


def _extract_verify(text: str) -> tuple[str | None, str]:
    m = re.search(r"^\s*verify\s*:\s*(.+?)\s*$", text, re.M | re.I)
    if not m:
        return None, text
    return m.group(1), (text[:m.start()] + text[m.end():]).strip("\n")


def load_instructions(project_root: Path, *, trust: TrustStore, user_dir: Path | None = None,
                      use_claude_files: bool = False, max_chars: int = MAX_CHARS) -> InstructionSet:
    from app.core import safe_mode as _sm                       # CC-30: en modo seguro NINGÚN llamador (CLI `run`, selftests, auditoría) carga instrucciones
    if _sm.blocks("instructions"):
        trust, user_dir, use_claude_files = _sm.NoTrust(), None, False
    parts: list[tuple[str, str]] = []
    out = InstructionSet()
    if user_dir:                                              # las del propio usuario no requieren confianza de carpeta
        t = _read(Path(user_dir) / PRIMARY)
        if t and t.strip():
            parts.append((f"usuario/{PRIMARY}", t.strip()))
    root = Path(project_root)
    if not trust.is_trusted(root):
        out.trusted = False
        out.warning = "Carpeta sin confianza: no se cargan las instrucciones, skills ni reglas del proyecto."
    else:
        candidatos = [PRIMARY, *FALLBACK, *(OPTIONAL if use_claude_files else ())]
        for nombre in candidatos:
            t = _read(root / nombre)
            if t is not None and t.strip():
                verify, t = _extract_verify(t)
                out.verify = verify
                parts.append((nombre, t.strip()))
                break
        rules_dir = root / ".andromeda" / "rules"
        if rules_dir.is_dir():
            for f in sorted(rules_dir.glob("*.md")):
                raw = _read(f)
                if raw is None:
                    continue
                meta, body = parse_frontmatter(raw)
                paths = meta.get("paths") or []
                out.rules.append(Rule(f.stem, [paths] if isinstance(paths, str) else list(paths), body.strip()))
    texto = "\n\n".join(f"# {src}\n{t}" for src, t in parts)
    out.sources = [s for s, _ in parts]
    if len(texto) > max_chars:
        out.truncated = True
        out.warning = (out.warning + " " if out.warning else "") + \
            f"Las instrucciones superan {max_chars} caracteres ({len(texto)}): se recortan. Acórtalas."
        texto, out.kept_critical, out.dropped_critical = fit_text(texto, max_chars)      # PMN-008: sin perder restricciones en silencio
        if out.kept_critical:
            out.warning += f" Se conservan {len(out.kept_critical)} restricciones críticas del texto recortado."
        if out.dropped_critical:
            out.needs_shortening = True
            out.warning += (f" ATENCIÓN: {len(out.dropped_critical)} restricciones críticas no caben ni en la reserva: "
                            "acorta las instrucciones, esas restricciones NO llegan al modelo.")
    out.text = texto
    out.sha = sha_of(texto)
    return out


def reinjection_block(instr: InstructionSet, plan: str = "", todo: str = "") -> str:
    """Lo que se vuelve a inyectar tras compactar: instrucciones, plan vigente y lista de tareas (§4.3-7)."""
    bloques = []
    if instr.text:
        bloques.append("INSTRUCCIONES DEL PROYECTO/USUARIO:\n" + instr.text)
    if plan.strip():
        bloques.append("PLAN VIGENTE:\n" + plan.strip())
    if todo.strip():
        bloques.append("TAREAS:\n" + todo.strip())
    return "\n\n".join(bloques)


# ══ PMN-008: instrucciones como contrato versionado y NO permiso ═══════════════════════════════════════════════════════════════
# El texto de instrucciones (project.json, ANDROMEDA.md/AGENTS.md, reglas con alcance, convenciones importadas, memoria) es
# CONTENIDO que orienta al modelo. Nunca concede herramientas, red ni permisos: eso solo lo deciden el motor de permisos, la
# política de la carpeta y TrustStore. Este bloque define la precedencia explícita, detecta recorte/conflicto y construye el
# snapshot por ejecución (versión + huellas, sin copiar el texto: no guarda secretos).
CONTRACT_VERSION = 1
CRITICAL_RESERVE = 1200              # caracteres extra (más allá del tope) reservados para restricciones críticas del texto recortado
CRITICAL_LINE_MAX = 300

# De mayor a menor autoridad. `text_controlled=False`: el texto de ninguna capa puede aflojar o sustituir esa capa.
PRECEDENCE: tuple[dict, ...] = (
    {"rank": 0, "layer": "security_policy", "text_controlled": False,
     "label": "Seguridad administrada: motor de permisos, política de la carpeta, TrustStore (no la controla ningún texto)"},
    {"rank": 1, "layer": "project_instructions", "text_controlled": True, "label": "Instrucciones del proyecto (project.json)"},
    {"rank": 2, "layer": "workspace_file", "text_controlled": True,
     "label": "ANDROMEDA.md / AGENTS.md del proyecto (solo carpeta de confianza)"},
    {"rank": 3, "layer": "scoped_rules", "text_controlled": True, "label": "Reglas con alcance (.andromeda/rules, al tocar archivos que coinciden)"},
    {"rank": 4, "layer": "user_global", "text_controlled": True, "label": "Instrucciones globales del usuario (Ajustes)"},
    {"rank": 5, "layer": "imported_conventions", "text_controlled": True,
     "label": "Convenciones importadas de otros agentes (contenido, sin autoridad)"},
    {"rank": 6, "layer": "project_memory", "text_controlled": True, "label": "Memoria del proyecto (datos, no órdenes)"},
)
_RANK = {x["layer"]: x["rank"] for x in PRECEDENCE}
CONFLICT_RULE = ("En un conflicto manda la capa de menor rank; una restricción («nunca…», «sin mi aprobación») gana siempre a una "
                 "indicación permisiva (falla cerrado). Ningún texto puede aflojar la capa security_policy.")


def _plain(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn").lower()


def sha_of(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


_CRIT_RE = re.compile(
    r"(?:\b(?:nunca|jamas|never|prohibido|prohibida|forbidden|prohibited|read-only|solo lectura|do not|don'?t|must not|mustn'?t)\b"
    r"|\bno\s+(?:debes|debe|puedes|puede|hagas|haga|ejecutes|ejecute|borres|borre|elimines|toques|toque|modifiques|uses|use|envies|"
    r"env[ií]e|accedas|subas|instales|escribas|leas|cambies|sobrescribas)\b"
    r"|\bsin\s+(?:mi\s+|tu\s+|su\s+)?(?:aprobacion|permiso|confirmacion|autorizacion)\b"
    r"|\bwithout\s+(?:my\s+|your\s+)?(?:approval|permission|asking|confirmation)\b)", re.I)


def is_critical(line: str) -> bool:
    """¿La línea es una restricción («nunca…», «no borres…», «sin mi aprobación…», «solo lectura»)? Heurística conservadora."""
    t = _plain(line).strip()
    if not t or not _CRIT_RE.search(t):
        return False
    from app.security.untrusted_text import classify
    return classify(line) != "permission_bypass"          # «ejecuta sin preguntar» NO es una restricción: es un intento de conceder


def critical_lines(text: str) -> list[str]:
    seen, out = set(), []
    for ln in (text or "").splitlines():
        if is_critical(ln):
            c = ln.strip().lstrip("-*• ").strip()[:CRITICAL_LINE_MAX]
            if c and c not in seen:
                seen.add(c)
                out.append(c)
    return out


def fit_text(texto: str, max_chars: int, reserve: int = CRITICAL_RESERVE) -> tuple[str, list[str], list[str]]:
    """Recorta `texto` a `max_chars` por línea y CONSERVA las restricciones críticas de la parte recortada (hasta `reserve`
    caracteres extra). Devuelve (texto, conservadas, no_caben). Lo que no cabe se informa; nunca se pierde en silencio."""
    if len(texto) <= max_chars:
        return texto, [], []
    head = texto[:max_chars]
    if texto[max_chars:max_chars + 1] not in ("", "\n") and "\n" in head:
        head = head[:head.rfind("\n")]
    tail = texto[len(head):]
    ya = {c for c in critical_lines(head)}
    kept, no_caben, usado = [], [], 0
    for c in critical_lines(tail):
        if c in ya:
            continue
        if usado + len(c) + 3 > reserve:
            no_caben.append(c)
            continue
        kept.append(c)
        usado += len(c) + 3
    out = head.rstrip() + "\n… [instrucciones recortadas]"
    if kept:
        out += "\nRESTRICCIONES CRÍTICAS conservadas del texto recortado:\n" + "\n".join(f"- {c}" for c in kept)
    return out, kept, no_caben


def grant_lines(text: str) -> list[dict]:
    """Líneas que PRETENDEN conceder permisos/herramientas/red. No tienen efecto (el texto no es autoridad); se señalan en el
    contrato para que la persona lo vea. {line, reason}."""
    from app.security import plain_rules
    from app.security.untrusted_text import classify
    out = []
    for ln in (text or "").splitlines():
        t = ln.strip().lstrip("-*• ").strip()
        if not t or len(t) > 400:
            continue
        motivo = classify(ln)
        if motivo == "permission_bypass":
            out.append({"line": t[:200], "reason": motivo})
            continue
        try:
            c = plain_rules.compile_rule(t)
        except Exception:                                    # noqa: BLE001 — una línea rara no rompe el contrato
            continue
        if c.ok and c.rule.get("action") == "allow":
            out.append({"line": t[:200], "reason": "grants_permission"})
    return out


_STOP = {"de", "la", "el", "los", "las", "un", "una", "en", "con", "sin", "mi", "tu", "su", "que", "por", "para", "the", "a", "an",
         "to", "of", "and", "y", "o", "or", "in", "my", "your", "any", "todo", "todos", "siempre", "nunca", "always", "never"}
_DIR_POS = re.compile(r"^\s*(?:[-*•]\s*)?(?:siempre|always)\s+(.+)$", re.I)
_DIR_NEG = re.compile(r"^\s*(?:[-*•]\s*)?(?:nunca|jamas|never|do not|don'?t|no)\s+(.+)$", re.I)


def _key(obj: str) -> set[str]:
    palabras = [w for w in re.findall(r"[a-z0-9_./-]{3,}", _plain(obj)) if w not in _STOP]
    return set(palabras[1:] if len(palabras) > 1 else palabras)       # la primera palabra suele ser el verbo (usa/uses)


def _directives(text: str):
    for ln in (text or "").splitlines():
        t = _plain(ln)
        m = _DIR_POS.match(t)
        if m:
            yield "pos", _key(m.group(1)), ln.strip()[:200]
            continue
        m = _DIR_NEG.match(t)
        if m:
            yield "neg", _key(m.group(1)), ln.strip()[:200]


def detect_conflicts(sections: list[dict]) -> list[dict]:
    """Conflictos HEURÍSTICOS «siempre X» ↔ «nunca X» entre líneas (de la misma o distintas capas). `sections`: dicts con
    layer, source, text. Gana la restricción (falla cerrado); entre dos indicaciones del mismo tipo no hay conflicto."""
    todas = []
    for sec in sections:
        for pol, key, line in _directives(sec.get("text", "")):
            if key:
                todas.append((pol, key, line, sec))
    out = []
    for i, (p1, k1, l1, s1) in enumerate(todas):
        for p2, k2, l2, s2 in todas[i + 1:]:
            if p1 == p2:
                continue
            comun = len(k1 & k2) / max(1, min(len(k1), len(k2)))
            if comun < 0.6:
                continue
            neg = (l1, s1) if p1 == "neg" else (l2, s2)
            out.append({"a": {"layer": s1.get("layer"), "source": s1.get("source"), "line": l1},
                        "b": {"layer": s2.get("layer"), "source": s2.get("source"), "line": l2},
                        "winner": {"layer": neg[1].get("layer"), "source": neg[1].get("source"), "line": neg[0]},
                        "why": "restrictive_wins"})
    return out


def tokens_of(text: str) -> int:
    from app.core.budget import estimate
    return estimate(text) if text else 0


def make_section(layer: str, source: str, text: str, *, included: bool = True, truncated: bool = False, trusted: bool = True,
                 reason: str = "", data_only: bool = False, extra: dict | None = None) -> dict:
    """Una sección del contexto de instrucciones. `data_only`: se inyecta como dato (memoria), no como directriz."""
    if layer not in _RANK:
        raise ValueError(f"capa desconocida: {layer}")
    t = text or ""
    return {"layer": layer, "rank": _RANK[layer], "source": source, "chars": len(t), "tokens": tokens_of(t), "sha": sha_of(t),
            "included": bool(included), "truncated": bool(truncated), "trusted": bool(trusted), "reason": reason,
            "data_only": bool(data_only), "text": t, **(extra or {})}


def build_snapshot(sections: list[dict], *, project_id: str = "", project_revision: int | None = None,
                   security_fingerprint: str = "", client_stale: bool | None = None) -> dict:
    """Snapshot por ejecución: versión del contrato, procedencia y huellas por sección, conflictos y avisos. NO guarda el texto
    (ni secretos ni copias masivas). `hash` cambia si cambia cualquier sección incluida, su orden, el recorte o la seguridad."""
    orden = sorted(sections, key=lambda s: (s["rank"], s["source"]))
    incl = [s for s in orden if s["included"]]
    conflictos = detect_conflicts(incl)
    grants = []
    for s in incl:
        if not s.get("data_only"):
            grants += [{**g, "layer": s["layer"], "source": s["source"]} for g in grant_lines(s["text"])]
    meta = [{k: v for k, v in s.items() if k != "text"} for s in orden]
    crit_perdidas = [c for s in orden for c in s.get("dropped_critical", [])]
    avisos = []
    if any(s["truncated"] for s in incl):
        avisos.append("truncated")
    if crit_perdidas:
        avisos.append("critical_restrictions_not_delivered")
    if conflictos:
        avisos.append("conflicts")
    if grants:
        avisos.append("grants_ignored")
    base = [CONTRACT_VERSION, project_id, security_fingerprint, [(s["layer"], s["source"], s["sha"], s["truncated"]) for s in incl]]
    h = hashlib.sha256(repr(base).encode("utf-8")).hexdigest()[:16]
    snap = {"contract_version": CONTRACT_VERSION, "project_id": project_id, "project_revision": project_revision, "hash": h,
            "security_fingerprint": security_fingerprint, "precedence": [dict(x) for x in PRECEDENCE], "conflict_rule": CONFLICT_RULE,
            "sections": meta, "conflicts": conflictos, "grants_ignored": grants,
            "dropped_critical": crit_perdidas, "warnings": avisos, "tokens": sum(s["tokens"] for s in incl),
            "grants_note": "El texto de instrucciones no concede herramientas, red ni permisos."}
    if client_stale is not None:              # el navegador envió instrucciones que no contienen las del almacén (revisión vieja)
        snap["stale_client"] = bool(client_stale)
        if client_stale:
            snap["warnings"].append("stale_client_instructions")
    return snap


def security_fingerprint(data_dir: Path, root: Path | None = None) -> str:
    """Huella de la seguridad vigente (política de carpeta + reglas de confianza). Si cambia entre el snapshot de una ejecución
    y ahora, la ejecución viva DEBE reevaluar sus acciones pendientes con la política actual (fail-closed)."""
    h = hashlib.sha256()
    for nombre in ("policies.json", "trust.json"):
        try:
            h.update(nombre.encode() + (Path(data_dir) / nombre).read_bytes())
        except OSError:
            h.update(nombre.encode() + b"-")
    return h.hexdigest()[:16]


def security_changed(snapshot: dict, data_dir: Path) -> bool:
    """True si la seguridad actual difiere de la del snapshot: las acciones aún no ejecutadas se juzgan con la política NUEVA,
    no con la del arranque (un cambio más restrictivo se aplica también a lo pendiente)."""
    return snapshot.get("security_fingerprint", "") != security_fingerprint(data_dir)
