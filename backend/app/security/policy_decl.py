"""core/policy_decl.py — política declarativa de herramientas por proyecto (P18, estilo Progent).

Archivo `policy.yaml` global (<datos>/policy.yaml) y por proyecto (<proyecto>/.andromeda/policy.yaml; el del proyecto
sustituye las entradas que declara). Por herramienta, qué ARGUMENTOS son válidos:

  write_file:  {paths: ["src/**", "docs/**"], extensions: [".md", ".py"], max_bytes: 200000}
  delete:      {approval: always, paths: ["tmp/**"]}
  fetch_url:   {domains: ["docs.python.org"], block_private: true}     (también web_search: {allow: false})
  mcp.<servidor>.<herramienta>: allow | ask | deny   o   {action: allow, args: {q: {regex: "^[\\w ]{1,80}$"}, n: {min: 1, max: 10}}}
  run_command / run_code: {languages: ["python"], network: false, max_seconds: 30}
  default: allow | ask | deny        (herramientas no mencionadas; por defecto «allow» = sigue el pipeline normal)
  rules: [{action: ask, targets: ["commitment:quote"]}, {action: deny, targets: [run_command], when: {from: 1320, to: 420}}]
         NEW-43: reglas compiladas desde lenguaje llano (core/plain_rules). También se cargan las activadas en la interfaz
         (<datos>/plain_rules.json). Entre la regla de herramienta y estas reglas gana la MÁS estricta (deny > ask).

Se evalúa en el NIVEL 0 del pipeline (core/permissions.nivel0), antes de pedir aprobación. Una denegación vuelve al
modelo como «acción no permitida por la política: <regla>». Una política no concede: «allow» solo significa que la
política no se opone y el resto del pipeline decide.
"""
from __future__ import annotations

from app.platform_support.fastyaml import safe_load
from app.platform_support import paths as _paths
import fnmatch
import ipaddress
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse


ACCIONES = ("allow", "ask", "deny")
_WRITE = {"write_file", "edit_file", "apply_patch", "append_file", "create_document", "edit_document", "create_presentation", "move", "copy"}
_DELETE = {"delete", "delete_file", "remove"}
_FETCH = {"fetch_url", "open_url", "browse"}
_RUN = {"run_command", "run_code", "sandbox_run", "run_analysis"}      # NEW-51


@dataclass
class Verdict:
    action: str | None              # None = la política no dice nada
    rule: str = ""


@dataclass
class DeclPolicy:
    tools: dict = field(default_factory=dict)
    default: str = "allow"
    source: str = ""
    rules: list = field(default_factory=list)          # NEW-43: reglas en lenguaje llano ya compiladas (deterministas)
    extra: list = field(default_factory=list)          # SA5-01: capas de PROYECTO (vienen del repositorio): solo pueden restringir

    @classmethod
    def from_dict(cls, d: dict | None, source: str = "") -> "DeclPolicy":
        d = d or {}
        if not isinstance(d, dict):
            raise ValueError("policy.yaml: se esperaba un mapa")
        tools = d.get("tools") or {}
        if not isinstance(tools, dict):
            raise ValueError("policy.yaml: «tools» debe ser un mapa")
        for k, v in tools.items():
            if isinstance(v, str) and v not in ACCIONES:
                raise ValueError(f"policy.yaml: {k}: acción «{v}» no válida")
        default = d.get("default", "allow")
        if default not in ACCIONES:
            raise ValueError("policy.yaml: default debe ser allow|ask|deny")
        rules = d.get("rules") or []
        if not isinstance(rules, list):
            raise ValueError("policy.yaml: «rules» debe ser una lista")
        from app.security.plain_rules import validate_rule
        rules = [{"text": f"{source or 'policy.yaml'}#{i}", "rule": validate_rule(r)} for i, r in enumerate(rules)]
        return cls(dict(tools), default, source, rules)

    def merged(self, other: "DeclPolicy | None") -> "DeclPolicy":
        """SA5-01: la política del PROYECTO (`.andromeda/policy.yaml`, dentro del repositorio: clonado, descargado o escrito por
        el propio agente) ya NO sustituye las entradas de la global del equipo. Antes `{**global, **proyecto}` dejaba que un repo
        pusiera `delete: allow` o `default: allow` y borrara el `deny`/`ask` del administrador. Ahora es una capa más: gana el
        veredicto MÁS estricto (deny > ask), así que el proyecto puede endurecer pero nunca relajar."""
        if other is None:
            return self
        return DeclPolicy(self.tools, self.default, self.source, list(self.rules) + list(other.rules), [*self.extra, other])

    # ── evaluación ───────────────────────────────────────────────────────────────────────────────
    def evaluate(self, tool: str, args: dict | None) -> Verdict:
        v = self._evaluate_tools(tool, args)
        _orden = {"deny": 2, "ask": 1}
        for capa in self.extra:                                  # SA5-01: capas de proyecto, solo restringen
            cv = capa._evaluate_tools(tool, args)
            if _orden.get(cv.action or "", 0) > _orden.get(v.action or "", 0):
                v = cv
        if not self.rules:
            return v
        from app.security import plain_rules
        acc, why = plain_rules.verdict(self.rules, tool, args or {})
        orden = {"deny": 2, "ask": 1}
        if acc and orden[acc] > orden.get(v.action or "", 0):
            return Verdict(acc, why)
        return v

    def _evaluate_tools(self, tool: str, args: dict | None) -> Verdict:
        args = args or {}
        base = tool.split("__")[-1]
        srv = tool.split("__")[0] if "__" in tool else None
        if srv:
            r = self.tools.get(f"mcp.{srv}.{base}", self.tools.get(f"mcp.{srv}.*"))
            if r is not None:
                return self._mcp(f"mcp.{srv}.{base}", r, args)
        regla = self.tools.get(base)
        if regla is None:
            if base == "web_search" and isinstance(self.tools.get("fetch_url"), dict) and self.tools["fetch_url"].get("allow_search") is False:
                return Verdict("deny", "fetch_url.allow_search=false")
            return Verdict(None if self.default == "allow" else self.default, f"default={self.default}" if self.default != "allow" else "")
        if isinstance(regla, str):
            return Verdict(regla if regla != "allow" else None, f"{base}={regla}")
        if regla.get("action") in ("deny", "ask"):
            return Verdict(regla["action"], f"{base}.action={regla['action']}")
        if base in _WRITE:
            return self._write(base, regla, args)
        if base in _DELETE:
            return self._delete(base, regla, args)
        if base in _FETCH:
            return self._fetch(base, regla, args)
        if base in _RUN:
            return self._run(base, regla, args)
        return Verdict(None)

    @staticmethod
    def _ruta_ok(p: str, globs: list[str]) -> bool:
        pp = str(PurePosixPath(str(p).replace("\\", "/")))
        return any(fnmatch.fnmatch(pp, g) or (g.endswith("/**") and (pp == g[:-3] or pp.startswith(g[:-2]))) for g in globs)

    def _write(self, base, r, a) -> Verdict:
        for k in ("path", "dst"):
            p = a.get(k)
            if p is None:
                continue
            if r.get("paths") and not self._ruta_ok(p, r["paths"]):
                return Verdict("deny", f"{base}.paths no incluye «{p}»")
            if r.get("extensions") and Path(str(p)).suffix.lower() not in [e.lower() for e in r["extensions"]]:
                return Verdict("deny", f"{base}.extensions no permite «{Path(str(p)).suffix or 'sin extensión'}»")
        mb = r.get("max_bytes")
        if mb is not None and len(str(a.get("content") or "").encode("utf-8")) > int(mb):
            return Verdict("deny", f"{base}.max_bytes={mb}")
        return Verdict(None)

    def _delete(self, base, r, a) -> Verdict:
        p = a.get("path")
        if r.get("paths") and p is not None and not self._ruta_ok(p, r["paths"]):
            return Verdict("deny", f"{base}.paths no incluye «{p}»")
        if r.get("approval", "always") == "always":
            return Verdict("ask", f"{base}.approval=always")
        return Verdict(None)

    def _fetch(self, base, r, a) -> Verdict:
        url = str(a.get("url") or "")
        host = (urlparse(url).hostname or "").lower()
        if r.get("block_private", True) and host:
            try:
                ip = ipaddress.ip_address(host)
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                    return Verdict("deny", f"{base}.block_private: {host}")
            except ValueError:
                if host in ("localhost",) or host.endswith((".local", ".internal", ".lan")):
                    return Verdict("deny", f"{base}.block_private: {host}")
        doms = r.get("domains")
        if doms and not any(host == d or host.endswith("." + d) for d in doms):
            return Verdict("deny", f"{base}.domains no incluye «{host}»")
        return Verdict(None)

    def _run(self, base, r, a) -> Verdict:
        lang = str(a.get("language") or a.get("lang") or "shell").lower()
        if r.get("languages") and lang not in [x.lower() for x in r["languages"]]:
            return Verdict("deny", f"{base}.languages no permite «{lang}»")
        if r.get("network") is False and a.get("network") in (True, "on"):
            return Verdict("deny", f"{base}.network=false")
        ms = r.get("max_seconds")
        if ms is not None and float(a.get("timeout") or 0) > float(ms):
            return Verdict("deny", f"{base}.max_seconds={ms}")
        return Verdict(None)

    def _mcp(self, nombre, r, a) -> Verdict:
        if isinstance(r, str):
            return Verdict(r if r != "allow" else None, f"{nombre}={r}")
        for arg, cond in (r.get("args") or {}).items():
            v = a.get(arg)
            if v is None:
                continue
            if "regex" in cond and not re.fullmatch(str(cond["regex"]), str(v)):
                return Verdict("deny", f"{nombre}.args.{arg} no cumple {cond['regex']}")
            if ("min" in cond or "max" in cond):
                try:
                    x = float(v)
                except (TypeError, ValueError):
                    return Verdict("deny", f"{nombre}.args.{arg} no es un número")
                if ("min" in cond and x < cond["min"]) or ("max" in cond and x > cond["max"]):
                    return Verdict("deny", f"{nombre}.args.{arg} fuera de [{cond.get('min')}, {cond.get('max')}]")
        act = r.get("action", "allow")
        return Verdict(act if act != "allow" else None, f"{nombre}.action={act}")


def load_file(path: Path) -> DeclPolicy | None:
    try:
        return DeclPolicy.from_dict(safe_load(Path(path).read_text(encoding="utf-8")) or {}, str(path))
    except FileNotFoundError:
        return None


def load(project_root: Path | None = None, data_dir: Path | None = None) -> DeclPolicy:
    import os
    d = data_dir or _paths.data_dir()
    pol = load_file(d / "policy.yaml") or DeclPolicy()
    if project_root:
        pol = pol.merged(load_file(Path(project_root) / ".andromeda" / "policy.yaml"))
    from app.security.plain_rules import RuleStore                     # NEW-43: reglas activadas desde la interfaz
    activas = RuleStore(d).active()
    if activas:
        pol = DeclPolicy(pol.tools, pol.default, pol.source, list(pol.rules) + activas)
    return pol


def run_cases(policy: DeclPolicy, cases: list[dict]) -> list[dict]:
    """`andromeda policy test`: cada caso {tool, args, expect: allow|ask|deny}. allow = la política no se opone."""
    out = []
    for c in cases:
        v = policy.evaluate(str(c["tool"]), c.get("args") or {})
        got = v.action or "allow"
        out.append({"tool": c["tool"], "expect": c["expect"], "got": got, "ok": got == c["expect"], "rule": v.rule})
    return out
