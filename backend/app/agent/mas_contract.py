"""agent/mas_contract.py — MAS-07 ContractSpec y validators (maestro §5.4).

Un contrato congela la INTERFAZ entre piezas (productor/consumidor): `symbols` nombre → firma normalizada, `version`, pruebas de contrato
(ids) y rutas propias. Su huella (`fingerprint`) cubre nombre+versión+firmas.
  · Cambiar una firma sin subir la versión se rechaza (`ContractError`); bajar la versión también.
  · `ContractRegistry.update` devuelve qué consumidores quedan INVALIDADOS: los que usan un símbolo cambiado o eliminado (o todo el
    contrato). Un símbolo añadido no invalida a quien no lo usa. El cambio solo de versión no invalida, pero sí lo rechaza el
    integrador (MAS-06), que exige que cada pieza esté construida contra la huella VIGENTE.
  · Validators: `validate_provider` (la pieza exporta todas las firmas) y `validate_consumer` (solo usa lo que existe, con la firma vigente),
    más validators extra inyectables. La ejecución de las pruebas de contrato la hace el integrador en el candidato.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from dataclasses import dataclass, field

_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_VER_RE = re.compile(r"^\d+(\.\d+){0,2}$")


class ContractError(Exception):
    pass


def norm_sig(sig: str) -> str:
    return " ".join(str(sig).split())


def _vkey(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


@dataclass(frozen=True)
class ContractSpec:
    name: str
    version: str
    symbols: dict = field(default_factory=dict)          # símbolo → firma
    tests: tuple = ()
    owned_paths: tuple = ()

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not _NAME_RE.match(self.name):
            raise ContractError(f"nombre de contrato no válido: «{str(self.name)[:40]}»")
        if not isinstance(self.version, str) or not _VER_RE.match(self.version):
            raise ContractError("version debe ser numérica (1, 1.2 o 1.2.3)")
        if not isinstance(self.symbols, dict) or not self.symbols:
            raise ContractError("el contrato necesita al menos un símbolo")
        if not all(isinstance(k, str) and k and isinstance(v, str) and v.strip() for k, v in self.symbols.items()):
            raise ContractError("symbols: nombre → firma (texto no vacío)")
        object.__setattr__(self, "symbols", {k: norm_sig(v) for k, v in sorted(self.symbols.items())})
        object.__setattr__(self, "tests", tuple(str(t) for t in self.tests))
        object.__setattr__(self, "owned_paths", tuple(str(p) for p in self.owned_paths))

    def sig_fingerprint(self, names=None) -> str:
        sel = {k: v for k, v in self.symbols.items() if names is None or k in names}
        return hashlib.sha256(json.dumps(sel, sort_keys=True).encode()).hexdigest()[:16]

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(json.dumps([self.name, self.version, self.symbols], sort_keys=True).encode()).hexdigest()[:16]

    def stamp(self) -> dict:
        """Marca que lleva cada pieza construida contra este contrato."""
        return {"name": self.name, "version": self.version, "fingerprint": self.fingerprint}


def diff(old: ContractSpec, new: ContractSpec) -> dict:
    o, n = old.symbols, new.symbols
    return {"added": sorted(set(n) - set(o)), "removed": sorted(set(o) - set(n)),
            "changed": sorted(k for k in set(o) & set(n) if o[k] != n[k])}


def validate_provider(spec: ContractSpec, exports: dict, extra=()) -> list[str]:
    """Violaciones de una pieza PRODUCTORA: símbolos que faltan o con otra firma. `extra` = validators (spec, exports) → [str]."""
    out = []
    for k, sig in spec.symbols.items():
        if k not in exports:
            out.append(f"falta el símbolo «{k}»")
        elif norm_sig(exports[k]) != sig:
            out.append(f"firma distinta en «{k}»: esperada «{sig}», hay «{norm_sig(exports[k])}»")
    for v in extra:
        out.extend(str(x) for x in v(spec, exports))
    return out


def validate_consumer(spec: ContractSpec, used: dict) -> list[str]:
    """Violaciones de un CONSUMIDOR: usa un símbolo inexistente o con una firma que ya no es la vigente."""
    out = []
    for k, sig in used.items():
        if k not in spec.symbols:
            out.append(f"usa «{k}», que el contrato no define")
        elif norm_sig(sig) != spec.symbols[k]:
            out.append(f"usa «{k}» con la firma «{norm_sig(sig)}»; la vigente es «{spec.symbols[k]}»")
    return out


def extract_py_signatures(source: str, names) -> dict:
    """Firmas reales (def/async def de nivel de módulo) de `source`: «nombre(args) -> ret». Lo que no existe no aparece."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise ContractError(f"código no analizable: {exc.msg}") from exc
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names:
            ret = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
            out[node.name] = f"{node.name}({ast.unparse(node.args)}){ret}"
    return out


class ContractRegistry:
    def __init__(self, on_invalidate=None) -> None:
        self._specs: dict[str, ContractSpec] = {}
        self._consumers: dict[str, dict] = {}        # task_id → {contract, symbols|None, built_version, built_sig}
        self._stale: dict[str, str] = {}
        self.history: list[dict] = []
        self._on_invalidate = on_invalidate

    def get(self, name: str) -> ContractSpec:
        if name not in self._specs:
            raise ContractError(f"contrato desconocido: {name}")
        return self._specs[name]

    def register(self, spec: ContractSpec) -> None:
        if spec.name in self._specs:
            raise ContractError("contrato ya registrado: usa update()")
        self._specs[spec.name] = spec
        self.history.append({"contract": spec.name, "version": spec.version, "event": "registered"})

    def add_consumer(self, task_id: str, name: str, symbols=None) -> None:
        """La tarea `task_id` se construye contra la versión/firmas VIGENTES de `name`; `symbols=None` = usa todo el contrato."""
        spec = self.get(name)
        used = None if symbols is None else sorted(set(symbols))
        if used is not None and (not used or set(used) - set(spec.symbols)):
            raise ContractError("el consumidor declara símbolos que el contrato no tiene")
        self._consumers[task_id] = {"contract": name, "symbols": used, "built_version": spec.version, "built_sig": spec.sig_fingerprint(used)}
        self._stale.pop(task_id, None)

    def update(self, new: ContractSpec) -> dict:
        old = self.get(new.name)
        d = diff(old, new)
        cambio_firma = bool(d["added"] or d["removed"] or d["changed"])
        if _vkey(new.version) < _vkey(old.version):
            raise ContractError("la versión del contrato no puede bajar")
        if cambio_firma and _vkey(new.version) == _vkey(old.version):
            raise ContractError("firma cambiada sin subir la versión del contrato")
        self._specs[new.name] = new
        afectados = []
        for tid, c in self._consumers.items():
            if c["contract"] != new.name or tid in self._stale:
                continue
            if c["built_sig"] != new.sig_fingerprint(c["symbols"]):             # lo que SÍ usa cambió o desapareció
                afectados.append(tid)
        reason = f"contrato {new.name} {old.version}→{new.version}"
        for tid in afectados:
            self._stale[tid] = reason
        self.history.append({"contract": new.name, "version": new.version, "event": "updated", "diff": d, "invalidated": list(afectados)})
        if afectados and self._on_invalidate:
            self._on_invalidate(list(afectados), reason)
        return {"diff": d, "invalidated": afectados, "version_changed": new.version != old.version}

    def is_stale(self, task_id: str) -> str | None:
        return self._stale.get(task_id)

    def stale_tasks(self) -> dict:
        return dict(self._stale)

    def rebuilt(self, task_id: str) -> None:
        """La tarea se reconstruyó contra el contrato vigente: vuelve a estar al día."""
        c = self._consumers[task_id]
        self.add_consumer(task_id, c["contract"], c["symbols"])

    def check_stamp(self, stamp: dict | None) -> str | None:
        """None si la marca de una pieza es la vigente; si no, el motivo (lo usa el integrador)."""
        if not stamp:
            return "la pieza no declara contrato"
        try:
            cur = self.get(str(stamp.get("name")))
        except ContractError as exc:
            return str(exc)
        if stamp.get("version") != cur.version or stamp.get("fingerprint") != cur.fingerprint:
            return f"contrato cambiado: la pieza usa {stamp.get('version')}/{stamp.get('fingerprint')}, vigente {cur.version}/{cur.fingerprint}"
        return None
