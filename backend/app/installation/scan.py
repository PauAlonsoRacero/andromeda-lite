"""core/install_scan.py — IN-04: escaneo estático de un componente ANTES de instalarlo. No ejecuta nada del paquete.

Reutiliza `skills.scanner` (reglas de scripts y prosa) y añade lo propio de una instalación: `allowed-tools` peligrosos, servidores MCP
stdio (línea de comandos que el agente arrancaría), hooks, red no declarada y rutas fuera del paquete. Una lista vacía NO significa
«segura»; el veredicto `peligroso` pone en cuarentena a todo lo que no sea integrado (como Hermes: incluso en un repositorio de confianza).
"""
from __future__ import annotations

import re
import shlex
from urllib.parse import urlsplit

from app.skills import scanner, spec

DANGER_TOOLS = frozenset({"bash", "shell", "sh", "powershell", "cmd", "run_command", "write", "edit", "multiedit", "write_file", "edit_file",
                          "delete", "delete_file", "move", "webfetch", "fetch", "http", "computer", "notebookedit", "*"})
WRITE_TOOLS = frozenset({"mcp", "task", "todowrite", "websearch"})
_SHELLS = {"sh", "bash", "zsh", "dash", "fish", "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe"}
_RUNNERS = {"npx", "uvx", "pipx", "bunx", "pnpx", "dlx", "npm", "pnpm", "yarn", "uv"}
_URL = re.compile(r"\b(?:https?|wss?|ftp|ssh|git)://[^\s'\"<>)]+", re.I)
_OUTSIDE = re.compile(r"(?:^|[\s='\"(])(?:\.\./|~[/\\]|\$HOME\b|%USERPROFILE%|[A-Za-z]:\\|/(?:etc|usr|var|root|home|Users|opt|bin|tmp)/)", re.I)
_PIN = re.compile(r"@\d[\w.\-+]*$|==\d|@[0-9a-f]{7,40}$|:\d[\w.\-]*$")


def classify_tool(tool: str) -> str:
    """read | write | danger. Una herramienta solicitada NO es un permiso: solo decide cuánta aprobación exige."""
    t = str(tool or "").strip().lower()
    base = t.split("(")[0].strip()
    if base in DANGER_TOOLS or t in ("bash(*)", "bash(*:*)") or (base.startswith("mcp__") and base.endswith("__*")) or t == "*":
        return "danger"
    if base in WRITE_TOOLS or base.startswith("mcp__"):
        return "write"
    return "read"


def _f(where: str, rule: str, sev: str, msg: str, excerpt: str = "") -> dict:
    return {"where": where, "rule": rule, "severity": sev, "message": msg, "excerpt": excerpt[:120]}


def _text_findings(where: str, data: bytes, script: bool) -> list[dict]:
    return [_f(where, x.rule, x.severity, x.message, x.excerpt) for x in scanner.scan_file(where, data, script=script)]


def _hosts(text: str) -> set[str]:
    out = set()
    for u in _URL.findall(text):
        h = (urlsplit(u).hostname or "").lower()
        if h:
            out.add(h)
    return out


def _declared_hosts(network) -> set[str]:
    out = set()
    for n in network or []:
        s = str(n).strip().lower()
        out.add((urlsplit(s).hostname or s) if "://" in s else s.split("/")[0].split(":")[0])
    return out


def scan_component(comp: dict, blobs: dict[str, bytes]) -> dict:
    """`blobs`: ruta → bytes de cada archivo. Devuelve {verdict: limpio|revisar|peligroso, findings, incomplete, network_hosts}."""
    fs: list[dict] = []
    texts: list[tuple[str, str]] = []                       # (dónde, texto) de todo lo que se ejecutaría o llamaría
    egress = False
    for rel, data in sorted(blobs.items()):
        fs += _text_findings(rel, data, spec.is_script(rel))
        if spec.is_script(rel):
            fs.append(_f(rel, "script-file", "media", "el paquete trae un script (no se ejecuta al instalar)"))
            texts.append((rel, data[:512 * 1024].decode("utf-8", "replace")))      # la prosa (enlaces de documentación) no cuenta como red
    for i, c in enumerate(comp.get("commands") or []):
        w = f"commands[{i}]"
        fs += _text_findings(w, str(c).encode(), True)
        fs.append(_f(w, "command", "media", "comando que se ejecutará tal cual se muestra", str(c)))
        texts.append((w, str(c)))
    for m in comp.get("mcp") or []:
        cmd, args = str(m.get("command") or ""), [str(a) for a in (m.get("args") or [])]
        w = f"mcp:{m.get('name')}"
        line = " ".join([cmd, *args])
        fs.append(_f(w, "mcp-stdio", "media", "servidor MCP stdio: el agente arrancará esta línea de comandos", line))
        fs += _text_findings(w, line.encode(), True)
        exe = cmd.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if exe in _SHELLS or any(a in ("-c", "-Command", "/c", "-EncodedCommand") for a in args):
            fs.append(_f(w, "mcp-shell", "alta", "el servidor se lanza a través de un intérprete de órdenes", line))
        if exe in _RUNNERS and not any(_PIN.search(a) for a in args):
            fs.append(_f(w, "mcp-unpinned", "media", "descarga y ejecuta un paquete sin versión fijada", line))
        texts.append((w, line))
    for i, h in enumerate(comp.get("hooks") or []):
        cmd = h.get("command") if isinstance(h, dict) else h
        w = f"hooks[{i}]"
        if cmd:
            fs.append(_f(w, "hook-command", "media", "hook que ejecuta código en eventos del agente", str(cmd)))
            fs += _text_findings(w, str(cmd).encode(), True)
            texts.append((w, str(cmd)))
    for t in [*(comp.get("allowed_tools") or []), *(comp.get("permissions") or [])]:
        if isinstance(t, str) and classify_tool(t) == "danger":
            fs.append(_f("allowed-tools", "dangerous-tool", "media", "herramienta peligrosa preaprobada (exige aprobación separada)", t))
    declared = _declared_hosts(comp.get("network"))
    found: set[str] = set()
    for w, tx in texts:
        found |= _hosts(tx)
        if w.startswith(("commands", "mcp:", "hooks")) and _OUTSIDE.search(tx):
            fs.append(_f(w, "path-outside", "media", "referencia rutas fuera del paquete o del ámbito", tx))
    if any(x["rule"] == "network-egress" for x in fs) and not declared and not found:
        fs.append(_f("package", "undeclared-network", "alta", "hace peticiones de red y el paquete no declara ninguna red"))
    for h in sorted(found - declared):
        fs.append(_f("package", "undeclared-network", "alta", f"accede a {h}, que no está declarado en `network`", h))
    incomplete = sorted({x["where"] for x in fs if x["rule"] in scanner.INCOMPLETE_RULES})
    sev = {x["severity"] for x in fs}
    verdict = "peligroso" if "alta" in sev else "revisar" if ("media" in sev or incomplete) else "limpio"
    seen, uniq = set(), []
    for x in fs:                                            # sin duplicados exactos, orden estable
        k = (x["where"], x["rule"], x["excerpt"])
        if k not in seen:
            seen.add(k)
            uniq.append(x)
    return {"verdict": verdict, "findings": uniq, "incomplete": incomplete, "network_hosts": sorted(found), "declared_network": sorted(declared)}


def command_line(m: dict) -> str:
    """Línea LITERAL de un servidor MCP (con comillas de shell solo para mostrarla sin ambigüedad)."""
    return " ".join(shlex.quote(x) for x in [str(m.get("command") or ""), *[str(a) for a in (m.get("args") or [])]])
