"""agent/mas_integrator.py — MAS-06 Integrador por candidato/lote (maestro §5.4). Lógica pura e inyectable.

  · El LOTE (p. ej. A+B de M04) se aplica a la vez sobre una COPIA temporal de la base (`base_dir`, nunca el repo del usuario) y se valida
    como un todo: no se exige que cada diente sea verde por separado.
  · Rechazo previo y barato: base distinta de la esperada, rutas inseguras o fuera de los recursos de la pieza, solapamiento entre piezas
    (no se finge independencia: se serializa), marca de contrato que no es la vigente (contrato cambiado) y violaciones de contrato.
  · El runner (inyectado; en producción, sandbox sin credenciales) debe ejecutar las pruebas sobre el CANDIDATO COMPLETO y devolver la huella del
    árbol que probó: un verde con otra huella (p. ej. el de una pieza aislada) se rechaza. `Piece.local_green` es solo informativo.
  · Un candidato fallido nunca llega al árbol aceptado: `publish` solo se llama con veredicto `accepted`, y el publicador por directorio
    restaura el estado anterior si falla a medias. El candidato temporal se borra siempre.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.agent.mas_contract import ContractRegistry, validate_provider

IGNORED_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache"})
MAX_FILES = 500
MAX_FILE_BYTES = 1_000_000


class IntegrationError(Exception):
    pass


@dataclass(frozen=True)
class Piece:
    id: str
    files: dict                                  # ruta relativa → contenido completo (texto)
    owned_paths: tuple = ()
    contract: dict | None = None                 # marca ContractSpec.stamp()
    exports: dict | None = None                  # firmas que exporta (para validate_provider)
    local_green: bool = False                    # informativo: NO cuenta como prueba integrada


@dataclass(frozen=True)
class GateResult:
    ok: bool
    candidate_fingerprint: str
    detail: str = ""
    tests: tuple = ()


@dataclass
class Verdict:
    status: str                                  # accepted | rejected
    reasons: list = field(default_factory=list)
    pieces: list = field(default_factory=list)
    candidate_fingerprint: str | None = None
    evidence: dict = field(default_factory=dict)
    published: bool = False


def _safe_rel(p: str) -> str:
    s = str(p).replace("\\", "/")
    if not s or s.startswith(("/", "~")) or ":" in s.split("/")[0] or ".." in s.split("/"):
        raise IntegrationError(f"ruta no segura: «{s[:60]}»")
    return s.strip("/")


def _within(path: str, owned) -> bool:
    return any(path == o.strip("/") or path.startswith(o.strip("/") + "/") for o in owned)


def tree_fingerprint(root: Path) -> str:
    h = hashlib.sha256()
    for dp, dn, fn in os.walk(root):
        dn[:] = sorted(d for d in dn if d not in IGNORED_DIRS)
        for f in sorted(fn):
            p = Path(dp) / f
            h.update(p.relative_to(root).as_posix().encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()[:16]


def _copy_base(base: Path, dest: Path) -> None:
    n = 0
    for dp, dn, fn in os.walk(base):
        dn[:] = [d for d in dn if d not in IGNORED_DIRS]
        for f in fn:
            src = Path(dp) / f
            if src.is_symlink():
                continue                                           # un symlink de la base no entra en el candidato
            n += 1
            if n > MAX_FILES * 20:
                raise IntegrationError("base demasiado grande para un candidato temporal")
            out = dest / src.relative_to(base)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)


class DirAccepted:
    """Árbol aceptado = un directorio. `publish` escribe los archivos del lote con copia de seguridad y restaura si algo falla."""
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def publish(self, candidate: Path, rels: list[str]) -> None:
        backups: dict[str, bytes | None] = {}
        raiz = self.root.resolve()
        for r in rels:                                           # SA5-04: ningún componente puede ser un enlace que saque del árbol
            dst = self.root / r
            padre = dst.parent.resolve()
            if dst.is_symlink() or (padre != raiz and raiz not in padre.parents):
                raise IntegrationError(f"destino con enlace simbólico o fuera del árbol aceptado: «{r[:60]}»")
        try:
            for r in rels:
                dst = self.root / r
                backups[r] = dst.read_bytes() if dst.exists() else None
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_name(dst.name + ".tmp-int")
                shutil.copyfile(candidate / r, tmp)
                os.replace(tmp, dst)
        except BaseException:
            for r, b in backups.items():
                dst = self.root / r
                if b is None:
                    dst.unlink(missing_ok=True)
                else:
                    dst.write_bytes(b)
            raise


def precheck(pieces: list[Piece], *, contracts: ContractRegistry | None, base_sha: str | None, expected_base_sha: str | None) -> list[str]:
    errs: list[str] = []
    if not pieces:
        return ["lote vacío"]
    if len({p.id for p in pieces}) != len(pieces):
        errs.append("ids de pieza duplicados")
    if expected_base_sha is not None and base_sha != expected_base_sha:
        errs.append(f"base distinta de la esperada ({str(base_sha)[:12]} ≠ {str(expected_base_sha)[:12]})")
    escritor: dict[str, str] = {}
    total = 0
    for p in pieces:
        if not p.files:
            errs.append(f"{p.id}: sin archivos")
        for rel, txt in p.files.items():
            total += 1
            try:
                r = _safe_rel(rel)
            except IntegrationError as exc:
                errs.append(f"{p.id}: {exc}")
                continue
            if not isinstance(txt, str) or len(txt.encode("utf-8", "ignore")) > MAX_FILE_BYTES:
                errs.append(f"{p.id}: contenido no válido o demasiado grande en «{r}»")
            if not _within(r, p.owned_paths):
                errs.append(f"{p.id}: «{r}» fuera de sus recursos propios")
            if r in escritor and escritor[r] != p.id:
                errs.append(f"solapamiento: «{r}» lo escriben {escritor[r]} y {p.id} (serializar o reasignar)")
            escritor[r] = p.id
        if contracts is not None:                                  # lote con contrato: toda pieza declara contra cuál se construyó
            motivo = contracts.check_stamp(p.contract)
            if motivo:
                errs.append(f"{p.id}: {motivo}")
            elif p.exports is not None:
                errs.extend(f"{p.id}: {v}" for v in validate_provider(contracts.get(p.contract["name"]), p.exports))
    if total > MAX_FILES:
        errs.append(f"demasiados archivos en el lote (máx. {MAX_FILES})")
    return errs


def integrate_batch(pieces: list[Piece], *, base_dir: str | Path, runner: Callable[[Path, list[Piece]], GateResult],
                    contracts: ContractRegistry | None = None, base_sha: str | None = None, expected_base_sha: str | None = None,
                    publish: Callable[[Path, list[str]], None] | None = None, work_dir: str | Path | None = None) -> Verdict:
    """Aplica el lote A+B COMPLETO en un candidato temporal, lo valida entero y solo si pasa lo publica. Todo o nada."""
    v = Verdict("rejected", pieces=[p.id for p in pieces])
    v.reasons = precheck(pieces, contracts=contracts, base_sha=base_sha, expected_base_sha=expected_base_sha)
    v.evidence["isolated_green_ignored"] = [p.id for p in pieces if p.local_green]
    if v.reasons:
        return v
    base = Path(base_dir)
    if not base.is_dir():
        v.reasons = ["base_dir no es un directorio"]
        return v
    with tempfile.TemporaryDirectory(prefix="mas-cand-", dir=str(work_dir) if work_dir else None) as tmp:
        cand = Path(tmp) / "candidate"
        cand.mkdir()
        _copy_base(base, cand)
        written: list[str] = []
        for p in pieces:
            for rel, txt in p.files.items():
                r = _safe_rel(rel)
                dst = (cand / r)
                if not dst.resolve().is_relative_to(cand.resolve()) or dst.is_symlink():
                    v.reasons.append(f"{p.id}: «{r}» escaparía del candidato")
                    return v
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(txt, encoding="utf-8")
                written.append(r)
        fp = tree_fingerprint(cand)
        v.candidate_fingerprint = fp
        try:
            res = runner(cand, list(pieces))
        except Exception as exc:                                    # noqa: BLE001 — un runner que revienta = candidato rechazado
            v.reasons = [f"el runner falló: {type(exc).__name__}"]
            return v
        v.evidence.update(scope="batch", tests=list(res.tests), detail=str(res.detail)[:500])
        if res.candidate_fingerprint != fp:
            v.reasons = ["la evidencia no corresponde a este candidato (otra huella de árbol): no se reutiliza verde ajeno"]
            return v
        if not res.ok:
            v.reasons = [f"el lote no pasa las pruebas integradas: {str(res.detail)[:200]}"]
            return v
        if contracts is not None:                                   # el contrato pudo cambiar mientras se probaba
            tarde = [f"{p.id}: {m}" for p in pieces if p.contract and (m := contracts.check_stamp(p.contract))]
            if tarde:
                v.reasons = tarde
                return v
        if publish is not None:
            try:
                publish(cand, sorted(set(written)))
            except Exception as exc:                                # noqa: BLE001
                v.reasons = [f"la publicación falló y se restauró el árbol aceptado: {type(exc).__name__}"]
                return v
            v.published = True
        v.status = "accepted"
    return v
