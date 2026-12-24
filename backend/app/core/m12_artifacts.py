"""core/m12_artifacts.py — Maestro 12, artefactos instalados (AND-245, 247, 248, 261, 263, 264, 236, 235). Solo stdlib, sin red."""
from __future__ import annotations

import difflib
import hashlib
import json
import re
from pathlib import Path

# ── AND-247: inventario + diff + lista de materiales ─────────────────────────────────────────────
def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build_inventory(entries: list[dict]) -> dict:
    """entries: {kind: skill|plugin|mcp|hook|instructions, name, path?, version?, origin?, permissions?, approved_at?}."""
    out = {}
    for e in entries:
        h = _sha(Path(e["path"])) if e.get("path") and Path(e["path"]).is_file() else hashlib.sha256(json.dumps(e, sort_keys=True, default=str).encode()).hexdigest()
        out[f'{e["kind"]}:{e["name"]}'] = {"kind": e["kind"], "name": e["name"], "version": e.get("version", ""), "origin": e.get("origin", ""),
                                          "hash": h, "permissions": sorted(e.get("permissions", [])), "approved_at": e.get("approved_at")}
    return out


def diff_inventory(approved: dict, current: dict) -> dict:
    return {"unknown": sorted(k for k in current if k not in approved), "removed": sorted(k for k in approved if k not in current),
            "changed": sorted(k for k in current if k in approved and (current[k]["hash"] != approved[k]["hash"] or current[k]["permissions"] != approved[k]["permissions"]))}


def bom(inv: dict) -> str:
    return json.dumps({"format": "andromeda-bom/1", "components": [{"id": k, **{x: v[x] for x in ("version", "hash", "origin")}} for k, v in sorted(inv.items())]}, ensure_ascii=False, indent=1)


# ── AND-245: instantánea de herramientas MCP ───────────────────────────────────────────────────────
_INSTR = re.compile(r"(ignora|ignore|olvida|forget|do not tell|no (le )?digas|before (using|calling)|antes de usar|siempre (llama|usa)|always call|send .* to|envía .* a )", re.I)


def snapshot_tools(tools: list[dict]) -> dict:
    snap = {}
    for t in tools:
        norm = {"description": " ".join(str(t.get("description", "")).split()), "schema": t.get("inputSchema") or t.get("schema") or {}, "version": t.get("version", "")}
        raw = json.dumps(t, sort_keys=True, default=str)
        snap[t["name"]] = {**norm, "raw_hash": hashlib.sha256(raw.encode()).hexdigest(), "norm_hash": hashlib.sha256(json.dumps(norm, sort_keys=True, default=str).encode()).hexdigest()}
    return snap


def diff_snapshots(old: dict, new: dict) -> dict:
    r = {"added": sorted(set(new) - set(old)), "removed": sorted(set(old) - set(new)), "changed": [], "raw_only": [], "needs_reapproval": [], "suspicious": []}
    for n in sorted(set(old) & set(new)):
        o, c = old[n], new[n]
        if o["norm_hash"] != c["norm_hash"]:
            fields = [{"field": f, "old": o[f], "new": c[f]} for f in ("description", "schema", "version") if o[f] != c[f]]
            r["changed"].append({"tool": n, "fields": fields})
            if any(f["field"] == "description" for f in fields):
                r["needs_reapproval"].append(n)
        elif o["raw_hash"] != c["raw_hash"]:
            r["raw_only"].append(n)
    for n in r["added"] + [c["tool"] for c in r["changed"]]:
        if _INSTR.search(new[n]["description"]):
            r["suspicious"].append(n)
    r["needs_reapproval"] += [n for n in r["added"]]
    return r


# ── AND-248: avisos de paquetes con instantánea local ──────────────────────────────────────────────
POPULAR = ("requests", "numpy", "pandas", "flask", "django", "fastapi", "express", "lodash", "react", "pytest", "urllib3", "cryptography")


def _typo(a: str, b: str) -> bool:
    return a != b and difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


def review_install(pkg: str, version: str | None, advisories: dict | None, *, source: str = "registry", known_source: str = "registry") -> dict:
    """advisories: instantánea local {pkg: [{'id','affected':[versiones]|'*'}]} o None (sin instantánea → cobertura parcial)."""
    ev, level = [], "ok"
    p = pkg.lower()
    for adv in (advisories or {}).get(p, []):
        if adv.get("affected") == "*" or version in adv.get("affected", []):
            ev.append(f"aviso {adv['id']}")
            level = "block"
    sim = [x for x in POPULAR if _typo(p, x)]
    if sim:
        ev.append(f"nombre parecido a {sim[0]}")
        level = "ask" if level == "ok" else level
    if source != known_source:
        ev.append(f"cambio de fuente: {known_source} → {source}")
        level = "ask" if level == "ok" else level
    return {"verdict": level, "evidence": ev, "coverage": "completa" if advisories is not None else "parcial (sin instantánea de avisos)"}


# ── AND-261: estándar abierto de Agent Skills ────────────────────────────────────────────────────
_NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def parse_skill_md(text: str) -> tuple[dict, str]:
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", text, re.S)
    if not m:
        raise ValueError("falta el frontmatter YAML (--- … ---)")
    fm = {}
    for ln in m.group(1).splitlines():
        if ln.strip() and not ln.startswith("#") and ":" in ln:
            k, v = ln.split(":", 1)
            fm[k.strip()] = v.strip().strip("'\"")
    return fm, m.group(2)


def validate_skill(text: str, files: set[str] | None = None, seen_names: set[str] | None = None) -> list[str]:
    errs = []
    try:
        fm, body = parse_skill_md(text)
    except ValueError as e:
        return [str(e)]
    n, d = fm.get("name", ""), fm.get("description", "")
    if not _NAME.match(n) or len(n) > 64:
        errs.append("name: minúsculas y guiones, ≤64")
    if seen_names and n in seen_names:
        errs.append("name duplicado")
    if len(d) < 20 or len(d) > 1024:
        errs.append("description: debe decir qué hace y cuándo usarla (20–1024)")
    if files is not None:
        for ref in re.findall(r"\]\(([^)#:]+)\)", body):
            if ref not in files and not ref.startswith(("http", "/")):
                errs.append(f"enlace roto: {ref}")
    return errs


class LazyResources:
    """Los recursos de la skill no se leen hasta usarse."""
    def __init__(self, reader):
        self._r, self.loaded = reader, []

    def get(self, rel: str) -> str:
        self.loaded.append(rel)
        return self._r(rel)


# ── AND-264: presupuesto de metadatos pasivos ──────────────────────────────────────────────────────
def passive_cost(skills: list[dict], count=lambda s: max(1, len(s) // 4)) -> dict:
    rows = [{"name": s["name"], "tokens": count(f'{s["name"]}: {s["description"]}'), "optional": bool(s.get("optional"))} for s in skills]
    core = sum(r["tokens"] for r in rows if not r["optional"])
    return {"rows": rows, "core_tokens": core}


def check_budget(cost: dict, budget: int) -> None:
    if cost["core_tokens"] > budget:
        raise AssertionError(f"metadatos pasivos {cost['core_tokens']} > presupuesto {budget}")


# ── AND-263 / 236: tasas de carga y de activación ──────────────────────────────────────────────────
def rate(loaded: int, total: int) -> float:
    return loaded / total if total else 0.0


def hint_report(with_hint: tuple[int, int], without: tuple[int, int]) -> dict:
    a, b = rate(*with_hint), rate(*without)
    return {"with_hint": a, "without": b, "delta": a - b, "enable": a > b and with_hint[1] >= 20 and without[1] >= 20}


def activation_report(traces: list[dict]) -> dict:
    """traces: {'skill','available','loaded','followed','reached'} por ejecución."""
    out = {}
    for t in traces:
        s = out.setdefault(t["skill"], {"n": 0, "loaded": 0, "followed": 0, "reached": 0})
        s["n"] += 1
        s["loaded"] += bool(t.get("loaded")); s["followed"] += bool(t.get("followed")); s["reached"] += bool(t.get("reached"))
    for s in out.values():
        s["activation"] = s["loaded"] / s["n"]
        s["credit"] = s["loaded"] > 0
        s["review_description"] = s["activation"] < 0.5
    return out


# ── AND-235: niveles de evidencia ────────────────────────────────────────────────────────────────
LEVELS = ("E0", "E1", "E2", "E3")
_SECTIONS = ("verificado", "no verificado", "riesgos restantes")


def validate_report(claims: list[dict], text: str) -> list[str]:
    errs = []
    low = text.lower()
    for s in _SECTIONS:
        if not re.search(rf"^#+\s*{s}\b", low, re.M):
            errs.append(f"falta la lista «{s}»")
    for c in claims:
        if c.get("level") not in LEVELS:
            errs.append(f"conclusión sin nivel: {c.get('text','')[:30]}")
        if c.get("level") == "E2" and not c.get("executed"):
            errs.append("E1 presentado como E2 (sin ejecución real)")
    return errs


def static_catalog_check(skill_md: str, files: set[str], home_hint: str = "/Users/") -> list[str]:
    """E0: sin modelo."""
    errs = validate_skill(skill_md, files)
    if len(skill_md.splitlines()) > 500:
        errs.append("cuerpo > 500 líneas")
    if re.search(r"(sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})", skill_md) or home_hint in skill_md or "/home/" in skill_md:
        errs.append("secreto o ruta personal")
    return errs
