"""registry.py — AND-313: registro unificado de capacidades (skills, plugins, herramientas MCP, subagentes, flujos).

Una ficha por capacidad. El índice se sincroniza por HASH: añadir/editar reindexa solo esa ficha. Los archivos de terceros nunca
se tocan: las correcciones de enrutado viven en una capa aparte (`overlay`) fijada al hash del original.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, fields, replace

KINDS = ("skill", "plugin", "mcp_tool", "subagent", "workflow")
RISKS = ("low", "medium", "high", "destructive")
TRUST_OK = ("approved",)


@dataclass
class Capability:
    id: str
    kind: str
    name: str
    desc_es: str = ""
    desc_en: str = ""
    examples: list[str] = field(default_factory=list)          # consultas reales (ES/EN)
    exclusions: list[str] = field(default_factory=list)        # cuándo NO aplica
    version: str = ""
    hash: str = ""
    origin: str = "local"
    trust: str = "approved"                                    # approved | unreviewed | blocked
    enabled: bool = True
    scan_findings: int = 0                                     # hallazgos del escáner (AND-244): >0 → no buscable
    tools: list[str] = field(default_factory=list)
    permissions: list[str] = field(default_factory=list)
    risk: str = "low"
    effects: bool = False                                      # efectos laterales externos
    confirm_policy: bool = False                               # declara política de confirmación
    platforms: list[str] = field(default_factory=list)         # vacío = todas
    models: list[str] = field(default_factory=list)            # vacío = cualquiera
    projects: list[str] = field(default_factory=list)          # vacío = todos
    token_cost: dict = field(default_factory=lambda: {"name": 8, "description": 40, "body": 400, "resources": 0})
    required_inputs: list[str] = field(default_factory=list)
    input_patterns: dict = field(default_factory=dict)         # entrada → regex que la detecta en la consulta
    consumes: list[str] = field(default_factory=list)
    produces: list[str] = field(default_factory=list)
    requires_vision: bool = False
    requires_tools: bool = False
    min_ctx: int = 0
    structured_output: bool = False
    min_model_level: str = ""                                  # low | mid | high | ultra
    translation_flags: dict = field(default_factory=dict)      # {"es": "machine"} → pendiente de revisión

    def compute_hash(self) -> str:
        d = asdict(self)
        for k in ("hash", "translation_flags"):
            d.pop(k, None)
        return hashlib.sha1(json.dumps(d, sort_keys=True, ensure_ascii=False).encode(), usedforsecurity=False).hexdigest()[:16]

    def texts(self) -> list[str]:
        """Textos indexables: nombre+descripción ES, descripción EN y cada ejemplo POR SEPARADO (similitud = máximo)."""
        out = [f"{self.name}. {self.desc_es}".strip(". "), f"{self.name}. {self.desc_en}".strip(". ")] + list(self.examples)
        vistos, res = set(), []
        for t in out:
            if t and t not in vistos:
                vistos.add(t)
                res.append(t)
        return res

    def searchable(self) -> bool:
        return self.enabled and self.trust in TRUST_OK and self.scan_findings == 0


_FIELDS = {f.name for f in fields(Capability)}


class CapabilityRegistry:
    def __init__(self):
        self._caps: dict[str, Capability] = {}
        self.overlay: dict[str, dict] = {}             # id → {"hash": hash del original, "patch": {...}}

    # ── altas y bajas ────────────────────────────────────────────────────────
    def upsert(self, cap: Capability) -> str:
        if cap.kind not in KINDS or cap.risk not in RISKS:
            raise ValueError(f"capacidad no válida: kind={cap.kind} risk={cap.risk}")
        nuevo = cap.compute_hash()
        old = self._caps.get(cap.id)
        if old and old.hash == nuevo and old is not cap:
            return "same"
        if old is cap and old.hash == nuevo:
            return "same"
        cap = replace(cap, hash=nuevo)                 # copia: editar el objeto devuelto por get() no cambia el registro sin upsert
        self._caps[cap.id] = cap
        return "updated" if old else "added"

    def remove(self, cap_id: str) -> bool:
        self.overlay.pop(cap_id, None)
        return self._caps.pop(cap_id, None) is not None

    def sync_kind(self, kind: str, caps: list[Capability]) -> dict:
        """Sincroniza todas las de un tipo (quita las que ya no están). Devuelve cuántas cambiaron."""
        st = {"added": 0, "updated": 0, "same": 0, "removed": 0}
        ids = {c.id for c in caps}
        for c in caps:
            st[self.upsert(c)] += 1
        for cid in [i for i, c in self._caps.items() if c.kind == kind and i not in ids]:
            self.remove(cid)
            st["removed"] += 1
        return st

    def get(self, cap_id: str) -> Capability | None:
        c = self._caps.get(cap_id)
        return replace(self._with_overlay(c)) if c else None

    def all(self) -> list[Capability]:
        return [self._with_overlay(c) for c in self._caps.values()]

    def searchable(self) -> list[Capability]:
        return [c for c in self.all() if c.searchable()]

    # ── capa de correcciones (no toca el original) ───────────────────────────
    def set_overlay(self, cap_id: str, patch: dict) -> None:
        c = self._caps.get(cap_id)
        if c is None:
            raise KeyError(cap_id)
        bad = set(patch) - _FIELDS
        if bad or {"id", "hash", "kind"} & set(patch):
            raise ValueError(f"campos no corregibles: {sorted(bad | ({'id', 'hash', 'kind'} & set(patch)))}")
        self.overlay[cap_id] = {"hash": c.hash, "patch": dict(patch)}

    def _with_overlay(self, c: Capability) -> Capability:
        o = self.overlay.get(c.id)
        if not o or o["hash"] != c.hash:               # el original cambió: la corrección caduca
            return c
        d = asdict(c) | o["patch"]
        return Capability(**d)

    def stale_overlays(self) -> list[str]:
        return [i for i, o in self.overlay.items() if i in self._caps and o["hash"] != self._caps[i].hash]

    def needs_review(self) -> list[str]:
        return [c.id for c in self.all() if c.translation_flags]

    def export_json(self) -> str:
        return json.dumps({"capabilities": [asdict(c) for c in self._caps.values()], "overlay": self.overlay}, ensure_ascii=False, indent=1)

    @classmethod
    def from_json(cls, raw: str) -> "CapabilityRegistry":
        d = json.loads(raw)
        r = cls()
        for x in d.get("capabilities", []):
            r._caps[x["id"]] = Capability(**{k: v for k, v in x.items() if k in _FIELDS})
        r.overlay = d.get("overlay", {})
        return r

    def index_items(self) -> dict[str, tuple[str, list[str]]]:
        """Para `VersionedIndex.sync`: solo lo buscable (lo no aprobado NO existe para el buscador)."""
        return {c.id: (c.hash, c.texts()) for c in self.searchable()}


# ── adaptadores desde los subsistemas existentes (lectura; no modifican nada) ──
def from_skill(sk, *, trust: str = "approved") -> Capability:
    body = getattr(sk, "body", "") or ""
    return Capability(id=f"skill:{sk.id}", kind="skill", name=sk.name, desc_en=getattr(sk, "description", "") or "",
                      examples=[t.strip() for t in str(getattr(sk, "triggers", "") or "").split(",") if t.strip()][:8],
                      tools=list(getattr(sk, "allowed_tools", None) or []), requires_tools=bool(getattr(sk, "allowed_tools", None)),
                      origin=getattr(sk, "plugin", "") or "local", trust=trust, token_cost={"name": 8, "description": 40, "body": max(1, len(body) // 4), "resources": 0})


def from_mcp_tool(server: str, name: str, description: str, *, risk: str = "low", effects: bool = False, schema: dict | None = None, trust: str = "approved") -> Capability:
    req = list((schema or {}).get("required", []))
    return Capability(id=f"mcp:{server}__{name}", kind="mcp_tool", name=name, desc_en=description or "", origin=server, trust=trust,
                      tools=[f"{server}__{name}"], risk=risk, effects=effects, requires_tools=True, required_inputs=req,
                      token_cost={"name": 8, "description": 40, "body": max(1, len(str(schema or {})) // 4), "resources": 0})


def from_subagent(spec) -> Capability:
    return Capability(id=f"agent:{spec.name}", kind="subagent", name=spec.name, desc_en=getattr(spec, "description", "") or "",
                      tools=list(getattr(spec, "tools", []) or []), requires_tools=bool(getattr(spec, "tools", None)))


def from_plugin(p: dict) -> Capability:
    return Capability(id=f"plugin:{p.get('id') or p.get('name')}", kind="plugin", name=str(p.get("name") or p.get("id")),
                      desc_en=str(p.get("description") or ""), origin=str(p.get("origin") or "local"), enabled=bool(p.get("enabled", True)),
                      trust="approved" if p.get("approved", True) else "unreviewed")
