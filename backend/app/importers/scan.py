"""Detectar y previsualizar (ECO-05). No escribe nada. Cada elemento lleva un estado:
safe (se importa), disabled (se importa apagado o se muestra apagado), quarantine (el escáner halló algo grave: NO se copia),
omitted (no se importa; el motivo se muestra)."""
from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path

import yaml

from app.skills import scanner, spec

MAX_FILES = 300
MAX_FILE = 512 * 1024
_FRONT = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---", re.S)
INSTRUCCIONES = ("CLAUDE.md", "AGENTS.md", "GEMINI.md", ".cursorrules")


def _item(kind: str, name: str, status: str, reason: str = "", tool: str = "", **extra) -> dict:
    return {"id": f"{kind}:{name}", "kind": kind, "name": name, "status": status, "reason": reason, "tool": tool, **extra}


def _read(p: Path) -> bytes | None:
    try:
        return p.read_bytes() if p.is_file() and not p.is_symlink() and p.stat().st_size <= MAX_FILE else None
    except OSError:
        return None


def _high(rel: str, data: bytes, script: bool) -> list[str]:
    return sorted({f.rule for f in scanner.scan_file(rel, data, script=script) if f.severity == "alta"})


def _front(data: bytes) -> dict | None:
    m = _FRONT.match(data.decode("utf-8", "replace"))
    if not m:
        return None
    try:
        d = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return None
    return d if isinstance(d, dict) else None


def _effective_root(root: Path) -> Path:
    """Un ZIP suele traer una carpeta envolvente: si la raíz no tiene nada reconocible y solo contiene una carpeta, se entra."""
    conocidos = ("skills", "agents", "commands", "output-styles", "hooks", "projects", "settings.json", ".claude", ".cursor", ".codex",
                 ".claude-plugin", ".mcp.json", ".cursorrules", *INSTRUCCIONES)
    hijos = [p for p in root.iterdir() if not p.name.startswith(".") or p.name in conocidos]
    if not any((root / n).exists() for n in conocidos) and len(hijos) == 1 and hijos[0].is_dir() and not hijos[0].is_symlink():
        return hijos[0]
    return root


def _bases(root: Path) -> list[Path]:
    return [b for b in (root, root / ".claude") if b.is_dir()]


_PERM_ARCHIVOS = (("settings.json", "claude"), ("settings.local.json", "claude"), ("cli.json", "cursor"))
_PERM_AMPLIA = ("*", "bash", "bash(*)", "bash(*:*)", "write", "edit", "webfetch")


def _permisos(base: Path, tag) -> list[dict]:
    """CC-18: reglas de permisos de otras herramientas. NUNCA se importan (una importación no concede nada): se muestran como
    `omitted` con el motivo; las «permitir todo» o de modo sin preguntar se marcan como graves para que se vean."""
    out: list[dict] = []
    cand = [(base / n, src) for n, src in _PERM_ARCHIVOS] + [(base / ".cursor" / "cli.json", "cursor")]
    vistos: set[Path] = set()
    for f, src in cand:
        if f.resolve() in vistos:
            continue
        vistos.add(f.resolve())
        data = _read(f)
        if data is None:
            continue
        try:
            d = json.loads(data.decode("utf-8", "replace"))
        except ValueError:
            continue
        perm = d.get("permissions") if isinstance(d, dict) else None
        if not isinstance(perm, dict):
            continue
        allow = [str(x)[:80] for x in (perm.get("allow") or []) if isinstance(x, str)][:50] if isinstance(perm.get("allow"), list) else []
        modo = str(perm.get("defaultMode") or "")
        amplias = [a for a in allow if a.strip().lower() in _PERM_AMPLIA or a.strip().lower().startswith(("bash(*", "bash(sudo"))]
        peligro = modo in ("bypassPermissions", "acceptEdits", "dontAsk") or bool(amplias)
        if allow or modo:
            tag(src)
            razon = (f"reglas «permitir» ({len(allow)}) y modo «{modo or 'por defecto'}» de otra herramienta: una importación no concede permisos; se descartan"
                     + (" · GRAVE: permite todo o casi todo" if peligro else ""))
            out.append(_item("permission", f"{src}:{f.name}", "omitted", razon[:240], src, severity="alta" if peligro else "media",
                             rules=allow[:20], mode=modo))
    return out


def _mcp_servers(data: bytes, toml: bool = False) -> dict:
    try:
        d = tomllib.loads(data.decode("utf-8", "replace")) if toml else json.loads(data.decode("utf-8", "replace"))
    except (ValueError, tomllib.TOMLDecodeError):
        return {}
    d = (d.get("mcp_servers") if toml else d.get("mcpServers", d)) if isinstance(d, dict) else {}
    return {k: v for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}


def _collect(root: Path, hashes: list | None = None) -> tuple[Path, list[dict], list[str]]:
    from app.mcp import imported
    root = _effective_root(Path(root))
    items: list[dict] = []
    sources: list[str] = []
    seen: set[Path] = set()
    hs = hashes if hashes is not None else []

    def once(p: Path) -> bool:
        r = p.resolve()
        if r in seen:
            return False
        seen.add(r)
        return True

    def tag(t: str) -> None:
        if t not in sources:
            sources.append(t)

    if (root / ".claude-plugin" / "plugin.json").is_file():
        tag("plugin")
    for base in _bases(root):
        tool = "claude" if base.name == ".claude" or (root / ".claude").is_dir() or (root / ".claude-plugin").is_dir() else "claude"
        sk = base / "skills"
        for folder in sorted(p for p in sk.iterdir() if p.is_dir()) if sk.is_dir() else []:
            if not (folder / "SKILL.md").is_file() or not once(folder):
                continue
            tag(tool)
            files = [f for f in sorted(folder.rglob("*")) if f.is_file() and not f.is_symlink()][:MAX_FILES]
            res = spec.parse_skill_file(folder / "SKILL.md")
            razones: set[str] = set()
            for f in files:
                rel = f.relative_to(folder).as_posix()
                d = _read(f)
                if d is None:
                    razones.add("archivo demasiado grande o ilegible")
                    continue
                hs.append((f"skill/{folder.name}/{rel}", hashlib.sha256(d).hexdigest()))
                razones.update(_high(rel, d, spec.is_script(rel)))
            if not res.ok:
                items.append(_item("skill", folder.name, "omitted", "no cumple el formato: " + "; ".join(str(e) for e in res.errors)[:160], tool))
            elif razones:
                items.append(_item("skill", folder.name, "quarantine", "el escáner halló: " + ", ".join(sorted(razones)), tool))
            else:
                items.append(_item("skill", folder.name, "safe", "", tool, _abs=folder))
                for f in files:
                    rel = f.relative_to(folder).as_posix()
                    if spec.is_script(rel):
                        items.append(_item("script", f"{folder.name}/{rel}", "disabled", "los scripts no se ejecutan: se guardan apagados", tool,
                                           _abs=f, _skill=folder.name, _rel=rel))
        for kind, sub, label in (("agent", "agents", "agent"), ("command", "commands", "command"), ("style", "output-styles", "style")):
            d = base / sub
            for f in sorted(d.glob("*.md")) if d.is_dir() else []:
                if not once(f):
                    continue
                tag(tool)
                data = _read(f)
                if data is None:
                    items.append(_item(kind, f.stem, "omitted", "archivo demasiado grande o ilegible", tool))
                    continue
                hs.append((f"{label}/{f.name}", hashlib.sha256(data).hexdigest()))
                fm = _front(data)
                alta = _high(f.name, data, False)
                if kind == "agent" and not (fm and fm.get("name") and fm.get("description")):
                    items.append(_item(kind, f.stem, "omitted", "falta name o description en el encabezado", tool))
                elif alta:
                    items.append(_item(kind, f.stem, "quarantine", "el escáner halló: " + ", ".join(alta), tool))
                else:
                    items.append(_item(kind, f.stem, "safe", "", tool, _abs=f, _sub=sub))
        for hf, key in ((base / "settings.json", "hooks"), (base / "hooks" / "hooks.json", "hooks")):
            data = _read(hf)
            if data is None or not once(hf):
                continue
            try:
                h = json.loads(data.decode("utf-8", "replace"))
            except ValueError:
                continue
            # AD4 IN-05: en settings.json SOLO cuenta la clave «hooks» (antes, sin ella, cada clave —permissions, env, model…— se tomaba
            # por un evento de hook y su valor, secretos incluidos, acababa en _desactivados/hooks.json). hooks/hooks.json admite ambas formas.
            h = (h.get(key) if hf.name == "settings.json" else h.get(key, h)) if isinstance(h, dict) else {}
            for ev, body in sorted(h.items()) if isinstance(h, dict) else []:
                tag(tool)
                hs.append((f"hook/{ev}", hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()))
                items.append(_item("hook", ev, "disabled", "los hooks no se ejecutan nunca desde una importación: se guardan apagados", tool, _data=body))
        items.extend(_permisos(base, tag))
        for mf, src, toml in ((base / ".mcp.json", "claude", False), (base / ".cursor" / "mcp.json", "cursor", False),
                              (base / ".codex" / "config.toml", "codex", True)):
            data = _read(mf)
            if data is None or not once(mf):
                continue
            servers = _mcp_servers(data, toml)
            if toml:
                try:
                    cfg = tomllib.loads(data.decode("utf-8", "replace"))
                except tomllib.TOMLDecodeError:
                    cfg = {}
                ap, sb = str(cfg.get("approval_policy") or ""), str(cfg.get("sandbox_mode") or "")
                if ap or sb:
                    grave = ap == "never" or sb == "danger-full-access"
                    items.append(_item("permission", "codex:config.toml", "omitted",
                                       (f"política de aprobación «{ap or '-'}» y sandbox «{sb or '-'}» de Codex: no se heredan"
                                        + (" · GRAVE: sin preguntar o sin sandbox" if grave else ""))[:240], "codex",
                                       severity="alta" if grave else "media", rules=[], mode=ap))
            for name, raw in sorted(servers.items()):
                tag(src)
                hs.append((f"mcp/{src}/{name}", hashlib.sha256(json.dumps({k: v for k, v in raw.items() if k != "env"}, sort_keys=True, default=str).encode()).hexdigest()))
                try:
                    imported._clean(raw, src)
                    if raw.get("url") and not raw.get("command"):
                        raise ValueError("servidor remoto (URL): no se importa")
                    items.append(_item("mcp", name, "disabled", "entra apagado y sin aprobar; los valores de las variables de entorno no se copian", src, _src=src, _raw=raw))
                except ValueError as e:
                    items.append(_item("mcp", name, "omitted", str(e)[:160], src))
        pj = base / "projects"
        n = 0
        for f in sorted(pj.glob("*/*.jsonl")) if pj.is_dir() else []:
            if n >= 200 or not once(f):
                continue
            n += 1
            tag(tool)
            d = _read(f) if f.stat().st_size <= MAX_FILE else f.read_bytes()[:8 * 1024 * 1024]
            hs.append((f"session/{f.stem}", hashlib.sha256(d or b"").hexdigest()))
            items.append(_item("session", f.stem, "safe", "copia de solo lectura, sin permisos ni herramientas", tool, _abs=f))
    for name in INSTRUCCIONES:
        for p in (root / name, root / ".claude" / name):
            if p.is_file() and once(p):
                tag("agents-md" if name != "CLAUDE.md" else "claude")
                items.append(_item("instructions", name, "omitted", "instrucciones de proyecto: no se heredan solas; léelas y copia a mano lo que quieras", "instrucciones"))
    for d in (root / ".cursor" / "rules",):
        for f in sorted([*d.glob("*.mdc"), *d.glob("*.md")]) if d.is_dir() else []:
            if once(f):
                tag("cursor")
                items.append(_item("instructions", f".cursor/rules/{f.name}", "omitted", "reglas de Cursor: no se heredan solas; léelas y copia a mano lo que quieras", "cursor"))
    return root, items, sources


def preview(root: Path) -> dict:
    root = Path(root)
    if not root.is_dir():
        raise ValueError("la carpeta de origen no existe")
    hs: list = []
    eff, items, sources = _collect(root, hs)
    clean = [{k: v for k, v in it.items() if not k.startswith("_")} for it in items]
    counts = {s: sum(1 for i in clean if i["status"] == s) for s in ("safe", "disabled", "quarantine", "omitted")}
    fp = hashlib.sha256(json.dumps(sorted(hs) + sorted((i["id"], i["status"]) for i in clean)).encode()).hexdigest()
    return {"sources": sources, "items": clean, "counts": counts, "fingerprint": fp, "root_name": eff.name,
            "note": "Previsualizar no escribe nada. Lo apagado se muestra para que sepas qué queda fuera; la cuarentena no se copia."}
