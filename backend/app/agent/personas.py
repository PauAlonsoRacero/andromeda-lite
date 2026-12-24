"""agent/personas.py — NEW-53: personas (perfiles de agente) versionadas, por conversación o proyecto.

Un perfil define instrucciones (estilo), herramientas permitidas, modelo preferido y presupuesto (rondas, tokens, segundos).
  · Solo RESTRINGE: las herramientas efectivas son la intersección con lo que ya ofrecía la sesión (y con el perfil de tarea
    de `permissions.PROFILES` si lo hay); el presupuesto es el mínimo. La política del usuario (reglas, policy.yaml,
    compromisos) la sigue aplicando `PermissionEngine` después: un perfil no puede usar una herramienta denegada.
  · Versionado: editar crea una versión nueva; una selección (conversación o proyecto) fija la versión elegida, así que
    cambiar un perfil no cambia en silencio las conversaciones que ya lo usan (se vuelve a elegir para pasar a la nueva).
  · Integrados (revisor, redactor, investigador): de solo lectura; se copian para personalizarlos.
  · Traza: el trabajo emite `{"type": "persona", id, version, fp, tools}` y un `state_change` con `what: persona` en el
    registro de eventos.
Datos: `<datos>/personas.json` (perfiles y selecciones). Sin migración: si falta, solo existen los integrados.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
import time
from pathlib import Path

FILE = "personas.json"
MAX_PERSONAS = 60
MAX_VERSIONS = 30
_NAME_TOOL = re.compile(r"^[a-z][a-z0-9_]{1,60}$")
_lock = threading.RLock()

_LECTURA = ["read_file", "search_files", "list_dir", "find_files", "find_symbol", "read_document"]
BUILTIN = {
    "revisor": {"name": "Revisor", "instructions": "Revisa con ojo crítico: señala errores, riesgos y dudas con la línea o el "
                "pasaje exactos. No reescribas ni cambies archivos; propone el cambio y deja que la persona decida.",
                "tools": _LECTURA, "model": "", "budget": {"rounds": 15}},
    "redactor": {"name": "Redactor", "instructions": "Escribe claro y directo, frases cortas, voz activa y estructura con títulos "
                 "breves. Mantén el tono que pida la persona y no inventes datos.",
                 "tools": _LECTURA + ["write_file", "edit_file", "create_document", "edit_document"], "model": "", "budget": {"rounds": 20}},
    "investigador": {"name": "Investigador", "instructions": "Investiga antes de responder: busca fuentes, contrasta al menos dos y "
                     "cita cada afirmación. Di lo que no has podido comprobar.",
                     "tools": _LECTURA + ["web_search", "fetch_url", "memory_search"], "model": "", "budget": {"rounds": 25}},
}


def _fp(v: dict) -> str:
    return hashlib.sha256(json.dumps({k: v.get(k) for k in ("instructions", "tools", "model", "budget")}, sort_keys=True,
                                     ensure_ascii=False).encode()).hexdigest()[:12]


def builtin(pid: str) -> dict | None:
    b = BUILTIN.get(pid)
    if b is None:
        return None
    v = {"id": pid, "version": 1, "builtin": True, **copy.deepcopy(b)}
    v["fp"] = _fp(v)
    return v


def _valida(d: dict, base: dict | None = None) -> dict:
    v = copy.deepcopy(base or {"name": "", "instructions": "", "tools": None, "model": "", "budget": {}})
    if "name" in d:
        v["name"] = " ".join(str(d["name"] or "").split())[:60]
    if "instructions" in d:
        v["instructions"] = str(d["instructions"] or "")[:4000]
    if "tools" in d:
        t = d["tools"]
        if t is not None and (not isinstance(t, list) or len(t) > 80 or any(not isinstance(x, str) or not _NAME_TOOL.match(x) for x in t)):
            raise ValueError("tools")
        v["tools"] = None if t is None else sorted(set(t))
    if "model" in d:
        v["model"] = str(d["model"] or "")[:120]
    if "budget" in d:
        b = d["budget"] or {}
        if not isinstance(b, dict):
            raise ValueError("budget")
        out = {}
        for k, hi in (("rounds", 100), ("tokens", 2_000_000), ("seconds", 7200)):
            if b.get(k) is not None:
                x = b[k]
                if isinstance(x, bool) or not isinstance(x, int) or not 1 <= x <= hi:
                    raise ValueError("budget")
                out[k] = x
        v["budget"] = out
    if not v["name"]:
        raise ValueError("name")
    return v


class PersonaStore:
    def __init__(self, data_dir: Path | str):
        self.path = Path(data_dir) / FILE

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return {"personas": d.get("personas") or {}, "bindings": d.get("bindings") or {}}
        except (OSError, ValueError):
            pass
        return {"personas": {}, "bindings": {}}

    def _save(self, d: dict) -> None:
        from app.platform_support.fsutil import atomic_write_text
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps(d, ensure_ascii=False, indent=1))

    def list(self) -> list[dict]:
        d = self._load()
        out = [builtin(k) for k in BUILTIN]
        for pid, p in d["personas"].items():
            out.append({**p["versions"][-1], "id": pid, "builtin": False, "versions": len(p["versions"])})
        return out

    def get(self, pid: str, version: int | None = None) -> dict | None:
        if pid in BUILTIN:
            return builtin(pid) if version in (None, 1) else None
        p = self._load()["personas"].get(pid)
        if p is None:
            return None
        vs = p["versions"]
        v = vs[-1] if version is None else next((x for x in vs if x["version"] == version), None)
        return {**v, "id": pid, "builtin": False} if v else None

    def create(self, data: dict) -> dict:
        v = _valida(data)
        with _lock:
            d = self._load()
            if len(d["personas"]) >= MAX_PERSONAS:
                raise ValueError("too_many")
            pid = "ps_" + hashlib.sha256(f"{v['name']}{time.time()}".encode()).hexdigest()[:8]
            v.update(version=1, created=time.time())
            v["fp"] = _fp(v)
            d["personas"][pid] = {"versions": [v]}
            self._save(d)
        return {**v, "id": pid, "builtin": False}

    def update(self, pid: str, data: dict) -> dict:
        if pid in BUILTIN:
            raise ValueError("builtin")
        with _lock:
            d = self._load()
            p = d["personas"].get(pid)
            if p is None:
                raise KeyError(pid)
            v = _valida(data, {k: p["versions"][-1][k] for k in ("name", "instructions", "tools", "model", "budget")})
            v.update(version=p["versions"][-1]["version"] + 1, created=time.time())
            v["fp"] = _fp(v)
            p["versions"] = (p["versions"] + [v])[-MAX_VERSIONS:]
            self._save(d)
        return {**v, "id": pid, "builtin": False}

    def delete(self, pid: str) -> bool:
        with _lock:
            d = self._load()
            if d["personas"].pop(pid, None) is None:
                return False
            d["bindings"] = {k: b for k, b in d["bindings"].items() if b["id"] != pid}
            self._save(d)
            return True

    def bind(self, kind: str, ref: str, pid: str | None) -> dict | None:
        """Elige (o quita, con None) el perfil de una conversación o un proyecto. Fija la versión actual."""
        if kind not in ("conv", "project") or not ref or len(ref) > 128:
            raise ValueError("kind")
        with _lock:
            d = self._load()
            key = f"{kind}:{ref}"
            if pid is None:
                d["bindings"].pop(key, None)
                self._save(d)
                return None
            v = self.get(pid)
            if v is None:
                raise KeyError(pid)
            d["bindings"][key] = {"id": pid, "version": v["version"], "at": time.time()}
            self._save(d)
            return d["bindings"][key]

    def bindings(self) -> dict:
        return self._load()["bindings"]


def resolve(data_dir, *, conv: str = "", project: str = "", explicit: str | None = None) -> dict | None:
    st = PersonaStore(data_dir)
    if explicit:
        return st.get(explicit)
    b = st.bindings()
    for key in (f"conv:{conv}" if conv else "", f"project:{project}" if project else ""):
        if key and key in b:
            return st.get(b[key]["id"], b[key]["version"])
    return None


def apply(persona: dict, *, only_tools: set | None, max_rounds: int, available: set[str]) -> dict:
    """Plan efectivo: herramientas (intersección), rondas (mínimo) y capa de sistema con el estilo."""
    tools = persona.get("tools")
    efectivas = set(available) if tools is None else set(tools) & set(available)
    if only_tools is not None:
        efectivas &= set(only_tools)
    b = persona.get("budget") or {}
    rondas = min(max_rounds, b["rounds"]) if b.get("rounds") else max_rounds
    sistema = (f"PERFIL «{persona['name']}» v{persona['version']} (estilo y foco elegidos por la persona; no cambia permisos):\n"
               f"{persona.get('instructions') or ''}").strip()
    return {"only_tools": efectivas, "max_rounds": rondas, "system": sistema, "tokens": b.get("tokens"), "seconds": b.get("seconds"),
            "trace": {"id": persona["id"], "version": persona["version"], "fp": persona.get("fp") or _fp(persona),
                      "tools": sorted(efectivas), "model": persona.get("model") or ""}}
