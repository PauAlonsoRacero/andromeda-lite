"""core/instruction_audit.py — CC-08: auditoría de las instrucciones del proyecto y coste en contexto de skills/herramientas MCP.

Solo LECTURA. Reutiliza lo que ya existe: `instructions.load_instructions` (tope MAX_CHARS, `fit_text`, restricciones críticas) y
`instructions.detect_conflicts` / `grant_lines` (contradicciones y líneas que pretenden conceder permisos; no tienen efecto).
Añade lo que faltaba:
  · el RECORTE EXACTO cuando las instrucciones superan el tope: desplazamiento, archivo y línea donde se corta y qué se pierde;
  · rutas citadas que no existen en el proyecto (heurística: se marca como tal);
  · líneas duplicadas;
  · coste en tokens por skill (línea del índice) y por herramienta MCP (esquema), con la señal «sin uso» solo si hay datos de uso.
Los arreglos son PROPUESTAS en forma de diff con huella de confirmación: nada se escribe sin `apply_proposal` y la copia previa queda
en la carpeta de datos (fuera del repositorio). Un archivo del repositorio es contenido no confiable: aquí solo se lee y se cuenta.
"""
from __future__ import annotations

import difflib
import hashlib
import re
import time
from pathlib import Path

from app.workspace import instructions as ins

PATH_TOKEN = re.compile(r"(?<![\w/.:@-])(?:\./)?([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+/?|[A-Za-z0-9_-]+\.(?:py|js|jsx|ts|tsx|md|json|ya?ml|toml|sh|cfg|ini|html|css|sql|txt))(?![\w/-])")
_SKIP_PATH = re.compile(r"^(?:https?:|www\.)|[*<>{}$|]|^\.\.|^/")
UNUSED_DAYS = 30
_DOMAINS = {".com", ".org", ".net", ".io", ".dev", ".app", ".ai", ".es", ".cat"}


def _tok(text: str) -> int:
    return ins.tokens_of(text)


def _split_sources(full: str) -> list[dict]:
    """El texto efectivo es `# <origen>\\n<cuerpo>` concatenado: lo parte con su desplazamiento inicial."""
    out = []
    for m in re.finditer(r"(?m)^# ([^\n]+)\n", full):
        out.append({"source": m.group(1), "start": m.start(), "body_start": m.end()})
    for i, s in enumerate(out):
        s["end"] = out[i + 1]["start"] if i + 1 < len(out) else len(full)
    return out


def _line_of(full: str, offset: int, sources: list[dict]) -> dict:
    src = next((s for s in sources if s["start"] <= offset < s["end"]), sources[-1] if sources else None)
    if src is None:
        return {"source": None, "line": None}
    antes = full[src["body_start"]:max(offset, src["body_start"])]
    return {"source": src["source"], "line": antes.count("\n") + 1}


def exact_cut(full: str, max_chars: int) -> dict | None:
    """El recorte que aplica `load_instructions` (misma regla que `fit_text`): dónde corta y qué cae fuera. None si cabe."""
    if len(full) <= max_chars:
        return None
    head = full[:max_chars]
    if full[max_chars:max_chars + 1] not in ("", "\n") and "\n" in head:
        head = head[:head.rfind("\n")]
    cut = len(head)
    dropped = full[cut:].lstrip("\n")
    fuentes = _split_sources(full)
    donde = _line_of(full, cut, fuentes)
    primera = dropped.splitlines()[0][:160] if dropped else ""
    _, kept, lost = ins.fit_text(full, max_chars)
    return {"max_chars": max_chars, "total_chars": len(full), "kept_chars": cut, "dropped_chars": len(full) - cut, "cut_offset": cut,
            "cut_source": donde["source"], "cut_line": donde["line"], "first_dropped_line": primera,
            "dropped_tokens": _tok(dropped), "kept_critical": kept, "dropped_critical": lost,
            "needs_shortening": bool(lost)}


def _missing_paths(root: Path, source: str, body: str, first_line: int = 1) -> list[dict]:
    out, vistos = [], set()
    for n, ln in enumerate(body.splitlines(), first_line):
        for m in PATH_TOKEN.finditer(ln):
            p = m.group(1).rstrip("/")
            if _SKIP_PATH.search(p) or any(p.lower().endswith(d) for d in _DOMAINS) or p in vistos:
                continue
            if "/" not in p and "." in p and ln.count(p) == 1 and not re.search(r"`" + re.escape(p) + r"`", ln):
                continue                                    # «config.py» suelto en prosa: solo se audita si va entre `comillas` o con carpeta
            vistos.add(p)
            try:
                existe = (root / p).exists()
            except OSError:
                existe = True
            if not existe:
                out.append({"source": source, "line": n, "path": p, "heuristic": True})
    return out


def _dups(source: str, body: str) -> list[dict]:
    vistos: dict[str, int] = {}
    out = []
    for n, ln in enumerate(body.splitlines(), 1):
        k = " ".join(ln.split()).lower()
        if len(k) < 12 or k.startswith("#") or k in ("---", "```"):
            continue
        if k in vistos:
            out.append({"source": source, "line": n, "first_line": vistos[k], "text": ln.strip()[:160]})
        else:
            vistos[k] = n
    return out


def audit_instructions(root: Path, *, trust, user_dir: Path | None = None, use_claude_files: bool = False,
                       max_chars: int = ins.MAX_CHARS) -> dict:
    """Informe de las instrucciones EFECTIVAS (con la confianza de carpeta actual). Nunca modifica nada."""
    root = Path(root)
    completo = ins.load_instructions(root, trust=trust, user_dir=user_dir, use_claude_files=use_claude_files, max_chars=10 ** 9)
    if not completo.trusted:
        return {"trusted": False, "warning": completo.warning, "sources": [], "total_chars": 0, "total_tokens": 0, "cut": None,
                "conflicts": [], "missing_paths": [], "duplicates": [], "grants_ignored": [], "proposals": [], "rules": []}
    full = completo.text
    fuentes = _split_sources(full)
    secciones, falta, dups, grants = [], [], [], []
    por_fuente = []
    for s in fuentes:
        cuerpo = full[s["body_start"]:s["end"]].rstrip("\n")
        por_fuente.append({"source": s["source"], "chars": len(cuerpo), "tokens": _tok(cuerpo)})
        secciones.append({"layer": "workspace_file", "source": s["source"], "text": cuerpo})
        base = root if not s["source"].startswith("usuario/") else root
        falta += _missing_paths(base, s["source"], cuerpo)
        dups += _dups(s["source"], cuerpo)
        grants += [{**g, "source": s["source"]} for g in ins.grant_lines(cuerpo)]
    for r in completo.rules:                                         # reglas con alcance: se cargan solo al tocar archivos que coinciden
        secciones.append({"layer": "scoped_rules", "source": f".andromeda/rules/{r.name}", "text": r.body})
        falta += _missing_paths(root, f".andromeda/rules/{r.name}", r.body)
    cut = exact_cut(full, max_chars)
    cambios = _proposals(root, fuentes, full, dups)
    return {"trusted": True, "sources": por_fuente, "total_chars": len(full), "total_tokens": _tok(full), "max_chars": max_chars, "cut": cut,
            "conflicts": ins.detect_conflicts(secciones), "missing_paths": falta, "duplicates": dups, "grants_ignored": grants,
            "rules": [{"name": r.name, "paths": r.paths, "tokens": _tok(r.body)} for r in completo.rules], "verify": completo.verify,
            "proposals": cambios}


# ── propuestas como diff (nada se escribe sin apply_proposal) ───────────────
def _proposals(root: Path, fuentes: list[dict], full: str, dups: list[dict]) -> list[dict]:
    out = []
    por_archivo: dict[str, set[int]] = {}
    for d in dups:
        if not d["source"].startswith("usuario/"):
            por_archivo.setdefault(d["source"], set()).add(d["line"])
    for src, lineas in por_archivo.items():
        p = root / src
        try:
            if p.is_symlink() or not p.is_file():
                continue
            texto = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        # los números de línea de `_dups` son del cuerpo SIN la línea `verify:` extraída: se recalculan sobre el archivo real
        nuevas, vistos, quitar = [], {}, 0
        for ln in texto.splitlines(keepends=True):
            k = " ".join(ln.split()).lower()
            if len(k) >= 12 and not k.startswith("#") and k not in ("---", "```"):
                if k in vistos:
                    quitar += 1
                    continue
                vistos[k] = 1
            nuevas.append(ln)
        if not quitar:
            continue
        nuevo = "".join(nuevas)
        diff = "".join(difflib.unified_diff(texto.splitlines(keepends=True), nuevas, f"a/{src}", f"b/{src}"))
        out.append({"id": f"dedup:{src}", "file": src, "kind": "remove_duplicate_lines", "removed_lines": quitar, "diff": diff,
                    "confirm": hashlib.sha256((src + "\0" + texto + "\0" + nuevo).encode("utf-8")).hexdigest()[:24]})
    return out


class AuditError(Exception):
    pass


def apply_proposal(root: Path, data_dir: Path, pid: str, confirm: str, *, trust, user_dir: Path | None = None) -> dict:
    """Aplica una propuesta TAL COMO SE MOSTRÓ (misma huella). Guarda antes una copia en la carpeta de datos (no en el repositorio)."""
    root = Path(root)
    rep = audit_instructions(root, trust=trust, user_dir=user_dir)
    prop = next((p for p in rep.get("proposals", []) if p["id"] == pid), None)
    if prop is None:
        raise AuditError("no existe esa propuesta (el archivo cambió desde que se mostró)")
    if confirm != prop["confirm"]:
        raise AuditError("lo que se aplicaría ya no es lo que se mostró")
    p = (root / prop["file"]).resolve()
    if root.resolve() not in p.parents or p.is_symlink():
        raise AuditError("ruta fuera del proyecto")
    antes = p.read_text(encoding="utf-8")
    bak_dir = Path(data_dir) / "instruction_audit_backups"
    bak_dir.mkdir(parents=True, exist_ok=True)
    bak = bak_dir / f"{int(time.time())}-{hashlib.sha1(str(p).encode(), usedforsecurity=False).hexdigest()[:8]}-{p.name}"
    bak.write_text(antes, encoding="utf-8")
    nuevas, vistos = [], set()
    for ln in antes.splitlines(keepends=True):
        k = " ".join(ln.split()).lower()
        if len(k) >= 12 and not k.startswith("#") and k not in ("---", "```"):
            if k in vistos:
                continue
            vistos.add(k)
        nuevas.append(ln)
    from app.platform_support.fsutil import atomic_write_text
    atomic_write_text(p, "".join(nuevas), mode=None)
    return {"applied": pid, "backup": bak.name, "removed_lines": prop["removed_lines"]}


# ── coste en contexto de extensiones ────────────────────────────────────────
def extension_costs(skills: list[dict], mcp_tools: list[dict], *, skill_usage: dict | None = None, now: float | None = None) -> dict:
    """`skills`: [{id, line}] (línea que ocupa en el índice); `mcp_tools`: [{server, name, description, schema}] (lo que se anuncia al modelo).
    `skill_usage`: {id: {activations, last_used, first_seen}} o None. Sin datos de uso NO se afirma que algo no se use."""
    now = now if now is not None else time.time()
    sk = []
    for s in skills:
        u = (skill_usage or {}).get(s["id"]) if skill_usage is not None else None
        n = int((u or {}).get("activations") or 0)
        ref = (u or {}).get("last_used") or (u or {}).get("first_seen")
        dias = round((now - float(ref)) / 86400, 1) if ref else None
        sin_uso = None if skill_usage is None else (n == 0 and (dias is None or dias >= UNUSED_DAYS))
        sk.append({"id": s["id"], "tokens": _tok(s["line"]), "activations": n if skill_usage is not None else None, "days_since_use": dias, "unused": sin_uso})
    mc = {}
    for t in mcp_tools:
        import json as _json
        coste = _tok(f"{t.get('name', '')} {t.get('description', '')} " + _json.dumps(t.get("schema") or {}, ensure_ascii=False, sort_keys=True))
        m = mc.setdefault(t.get("server", "?"), {"server": t.get("server", "?"), "tools": 0, "tokens": 0, "heaviest": []})
        m["tools"] += 1
        m["tokens"] += coste
        m["heaviest"].append({"tool": t.get("name"), "tokens": coste})
    for m in mc.values():
        m["heaviest"] = sorted(m["heaviest"], key=lambda x: -x["tokens"])[:3]
    sk.sort(key=lambda x: -x["tokens"])
    servidores = sorted(mc.values(), key=lambda x: -x["tokens"])
    return {"skills": sk, "skills_tokens": sum(s["tokens"] for s in sk), "usage_known": skill_usage is not None,
            "unused_skill_tokens": sum(s["tokens"] for s in sk if s["unused"]) if skill_usage is not None else None,
            "mcp": servidores, "mcp_tokens": sum(m["tokens"] for m in servidores), "mcp_usage_known": False,
            "note": "El coste es el de anunciarlas al modelo en cada petición. El uso de herramientas MCP no se registra: no se marca ninguna como «sin uso»."}
