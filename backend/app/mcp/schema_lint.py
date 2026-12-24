"""schema_lint.py — AND-89: linter ESTÁTICO de esquemas y descripciones de herramientas (nativas y MCP).

Solo informa: nunca cambia una descripción ni un esquema (cambiarlos rompería el prefijo KV). Un lint no garantiza buena selección
de herramientas (eso se mide con AND-87) y las descripciones largas gastan presupuesto de contexto (AND-11), por eso hay un tope.

Reglas (código · gravedad):
  SL-NAME          error  nombre fuera de [A-Za-z][A-Za-z0-9_.-]{0,63}
  SL-DESC-MISSING  error  sin descripción (o de menos de 20 caracteres)
  SL-DESC-WHEN     warn   no dice cuándo usarla
  SL-DESC-WHEN-NOT warn   no dice cuándo NO usarla / qué usar en su lugar
  SL-DESC-FAILURE  warn   no documenta modos de fallo / qué devuelve
  SL-DESC-LONG     warn   descripción de más de MAX_DESC caracteres
  SL-SCHEMA-ROOT   error  el esquema no es un objeto
  SL-SCHEMA-EXTRA  error  no prohíbe propiedades extra (`additionalProperties: false`)
  SL-PARAM-TYPE    error  parámetro sin tipo (ni enum/const/anyOf/oneOf/$ref)
  SL-PARAM-DESC    warn   parámetro sin descripción
  SL-PARAM-RANGE   warn   entero/número sin `minimum`/`maximum`
  SL-PARAM-ITEMS   error  array sin `items`
  SL-ENUM          error  enum vacío, con duplicados o con valores de otro tipo
  SL-REQUIRED      error  `required` nombra una propiedad que no existe
  SL-NEAR-DUP      warn   descripción casi idéntica a la de otra herramienta (Jaccard de palabras >= NEAR_DUP)
Cada hallazgo: Finding(tool, rule, field, severity, msg). La clave estable para el baseline es «tool|rule|field».
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
MIN_DESC = 20
MAX_DESC = 900
NEAR_DUP = 0.8
_WHEN = re.compile(r"\b(cuando|úsala|usala|úsalo|usa |usar|para (?:leer|crear|buscar|listar|ver|obtener|abrir|ejecutar|escribir|"
                   r"editar|borrar|enviar|consultar|generar)|when|use (?:this|it|to)|use for|used to|to (?:read|create|search|list))", re.I)
_WHEN_NOT = re.compile(r"\b(no (?:la |lo )?(?:uses?|usar|sirve|vale|es para)|nunca|en vez de|en lugar de|salvo|excepto|distint[oa] de|"
                       r"do not|don't|not for|instead of|rather than|unlike|only for|solo para|solo sirve)", re.I)
_FAIL = re.compile(r"\b(falla|fallo|error|devuelve|retorna|si no|si el|si la|sin |no existe|límite|máximo|returns?|fails?|raises?|"
                   r"throws?|if (?:the|no)|otherwise|empty|vacío|vacía)", re.I)
_TYPED_ALT = ("enum", "const", "anyOf", "oneOf", "allOf", "$ref")
_ERR, _WARN = "error", "warn"


@dataclass(frozen=True)
class Finding:
    tool: str
    rule: str
    field: str
    severity: str
    msg: str

    @property
    def key(self) -> str:
        return f"{self.tool}|{self.rule}|{self.field}"

    def to_dict(self) -> dict:
        return {"tool": self.tool, "rule": self.rule, "field": self.field, "severity": self.severity, "msg": self.msg}


def normalize(tool) -> dict:
    """Acepta Tool nativa, MCPTool, esquema {type:function,function:{…}} o dict plano → {name, description, schema}."""
    if isinstance(tool, dict):
        d = tool.get("function") if isinstance(tool.get("function"), dict) else tool
        sc = d.get("parameters", d.get("input_schema", d.get("inputSchema")))
        return {"name": str(d.get("name") or ""), "description": str(d.get("description") or ""), "schema": sc}
    sc = getattr(tool, "parameters", None)
    if sc is None:
        sc = getattr(tool, "input_schema", None)
    return {"name": str(getattr(tool, "name", "") or ""), "description": str(getattr(tool, "description", "") or ""), "schema": sc}


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-záéíóúñü0-9]{3,}", text.lower())}


def _jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b and (a | b) else 0.0


def _lint_prop(tool: str, path: str, sp, out: list[Finding]) -> None:
    if not isinstance(sp, dict):
        out.append(Finding(tool, "SL-PARAM-TYPE", path, _ERR, "el parámetro no es un esquema (objeto)"))
        return
    typ = sp.get("type")
    if not typ and not any(k in sp for k in _TYPED_ALT):
        out.append(Finding(tool, "SL-PARAM-TYPE", path, _ERR, "falta «type»"))
    if not str(sp.get("description") or "").strip():
        out.append(Finding(tool, "SL-PARAM-DESC", path, _WARN, "falta «description»"))
    if typ in ("integer", "number") and "minimum" not in sp and "maximum" not in sp and "exclusiveMinimum" not in sp and "enum" not in sp:
        out.append(Finding(tool, "SL-PARAM-RANGE", path, _WARN, "sin «minimum»/«maximum»"))
    if typ == "array" and "items" not in sp:
        out.append(Finding(tool, "SL-PARAM-ITEMS", path, _ERR, "array sin «items»"))
    if "enum" in sp:
        en = sp["enum"]
        if not isinstance(en, list) or not en:
            out.append(Finding(tool, "SL-ENUM", path, _ERR, "enum vacío o no es lista"))
        else:
            tags = [json.dumps(v, sort_keys=True) for v in en]
            if len(set(tags)) != len(tags):
                out.append(Finding(tool, "SL-ENUM", path, _ERR, "enum con valores duplicados"))
            pyt = {"string": str, "integer": int, "number": (int, float), "boolean": bool}.get(typ)
            if pyt and any(not isinstance(v, pyt) or (typ != "boolean" and isinstance(v, bool)) for v in en):
                out.append(Finding(tool, "SL-ENUM", path, _ERR, f"valores del enum que no son de tipo {typ}"))
    if isinstance(sp.get("items"), dict):
        _lint_prop(tool, path + "[]", sp["items"], out)
    if typ == "object" and isinstance(sp.get("properties"), dict):
        if sp.get("additionalProperties") is not False:
            out.append(Finding(tool, "SL-SCHEMA-EXTRA", path, _ERR, "objeto anidado sin «additionalProperties: false»"))
        for k, v in sp["properties"].items():
            _lint_prop(tool, f"{path}.{k}", v, out)


def lint_tool(tool) -> list[Finding]:
    n = normalize(tool)
    name, desc, sc = n["name"], n["description"].strip(), n["schema"]
    t = name or "<sin nombre>"
    out: list[Finding] = []
    if not NAME_RE.match(name):
        out.append(Finding(t, "SL-NAME", "name", _ERR, "nombre vacío o con caracteres no permitidos"))
    if len(desc) < MIN_DESC:
        out.append(Finding(t, "SL-DESC-MISSING", "description", _ERR, f"descripción ausente o de menos de {MIN_DESC} caracteres"))
    else:
        if not _WHEN.search(desc):
            out.append(Finding(t, "SL-DESC-WHEN", "description", _WARN, "no dice cuándo usarla"))
        if not _WHEN_NOT.search(desc):
            out.append(Finding(t, "SL-DESC-WHEN-NOT", "description", _WARN, "no dice cuándo NO usarla ni qué usar en su lugar"))
        if not _FAIL.search(desc):
            out.append(Finding(t, "SL-DESC-FAILURE", "description", _WARN, "no documenta qué devuelve ni cómo falla"))
        if len(desc) > MAX_DESC:
            out.append(Finding(t, "SL-DESC-LONG", "description", _WARN, f"{len(desc)} caracteres (> {MAX_DESC}): gasta presupuesto de contexto"))
    if not isinstance(sc, dict) or sc.get("type") != "object":
        out.append(Finding(t, "SL-SCHEMA-ROOT", "schema", _ERR, "el esquema de parámetros debe ser type: object"))
        return out
    if sc.get("additionalProperties") is not False:
        out.append(Finding(t, "SL-SCHEMA-EXTRA", "schema", _ERR, "admite propiedades extra: declara «additionalProperties: false»"))
    props = sc.get("properties") if isinstance(sc.get("properties"), dict) else {}
    for k, v in props.items():
        _lint_prop(t, k, v, out)
    for r in sc.get("required") or []:
        if r not in props:
            out.append(Finding(t, "SL-REQUIRED", str(r), _ERR, "«required» nombra una propiedad inexistente"))
    return out


def lint_tools(tools) -> list[Finding]:
    """Cada herramienta + duplicados casi idénticos entre ellas (aviso en ambas, campo «description»)."""
    ts = [normalize(t) for t in tools]
    out: list[Finding] = []
    for t in tools:
        out += lint_tool(t)
    ws = [(t["name"], _words(t["description"])) for t in ts]
    seen: set[str] = set()
    for i, (na, wa) in enumerate(ws):
        for nb, wb in ws[i + 1:]:
            if na != nb and len(wa) >= 4 and _jaccard(wa, wb) >= NEAR_DUP:
                for x, y in ((na, nb), (nb, na)):
                    f = Finding(x, "SL-NEAR-DUP", "description", _WARN, f"descripción casi idéntica a la de «{y}»")
                    if f.key + y not in seen:
                        seen.add(f.key + y)
                        out.append(f)
    return out


def failing(findings, baseline: set[str] | None = None, *, strict: bool = False) -> list[Finding]:
    """Hallazgos NUEVOS (fuera del baseline) que hacen fallar: errores siempre; avisos solo con `strict`."""
    base = baseline or set()
    return [f for f in findings if f.key not in base and (strict or f.severity == _ERR)]


def load_baseline(path: Path) -> set[str]:
    try:
        return set(json.loads(Path(path).read_text(encoding="utf-8")).get("findings") or [])
    except (OSError, ValueError):
        return set()


def lint_mode() -> str:
    """ANDROMEDA_MCP_SCHEMA_LINT: «warn» (por defecto, solo avisa y guarda el informe) | «off»."""
    return "off" if os.environ.get("ANDROMEDA_MCP_SCHEMA_LINT", "warn").strip().lower() in ("0", "off", "false", "no") else "warn"


def lint_server(client_tools) -> list[Finding]:
    """Evalúa las herramientas de un servidor MCP recién registrado (solo informa; no bloquea nada). Sin secretos: solo nombres y reglas."""
    return lint_tools(list(client_tools)) if lint_mode() != "off" else []


def lint_report(manager, server_id: str, client, logger) -> None:
    """Gancho de registro del MCPManager: guarda el informe en `manager.schema_lint[server_id]` y avisa en el log. Nunca falla ni bloquea."""
    try:
        hallazgos = lint_server(getattr(client, "tools", []) or [])
        if not hasattr(manager, "schema_lint"):
            manager.schema_lint = {}
        manager.schema_lint[server_id] = [f.to_dict() for f in hallazgos]
        if hallazgos:
            errs = sum(f.severity == _ERR for f in hallazgos)
            logger.warning(f"MCP [{server_id}]: lint de esquemas: {errs} errores y {len(hallazgos) - errs} avisos (solo informativo)")
    except Exception as exc:                                   # noqa: BLE001 — informativo: jamás impide conectar
        logger.debug(f"MCP [{server_id}]: lint de esquemas no disponible: {exc}")
