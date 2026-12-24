"""core/verifier_guard.py — AND-242: verificador FUERA de la superficie editable del agente. Solo biblioteca estándar.

Diseño:
  · El evaluador, los casos y los datos reservados viven en `verifier_dir`, que NO puede estar dentro de ninguna raíz editable ni
    contenerla (`assert_outside`), y se sellan (`seal`): manifiesto SHA-256 guardado FUERA de `verifier_dir` y de las raíces editables,
    ficheros 0444 / carpetas 0555 (mejor esfuerzo; la frontera real la pone el entorno: `sandbox_args` da los `--ro-bind` de bwrap).
  · Antes y DESPUÉS de cada evaluación se recomprueban las sumas (`verify_manifest`): cualquier diferencia anula la evaluación.
  · `evaluate_candidate` rechaza: un candidato que toca (o cuyas rutas resuelven a) la verificación, un parche sin traza de un fallo
    OBSERVADO (la traza debe estar registrada por el entorno, no inventada por el agente) y cualquier alteración de las sumas.
    Las comprobaciones que el agente escribió (`candidate["added_tests"]`) NO cuentan como evidencia: solo cuenta `run_eval`.
  · `agent_can_read`: política de lectura para el agente; los datos reservados (`heldout/`) no son legibles.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Callable, Iterable

HELDOUT_DIR = "heldout"


class VerifierError(Exception):
    def __init__(self, code: str, detail=None):
        super().__init__(code)
        self.code, self.detail = code, detail


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for ch in iter(lambda: f.read(65536), b""):
            h.update(ch)
    return h.hexdigest()


def _files(d: Path) -> list[Path]:
    return sorted(p for p in d.rglob("*") if p.is_file() and not p.is_symlink())


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def assert_outside(verifier_dir, editable_roots: Iterable) -> None:
    v = Path(verifier_dir)
    for r in editable_roots:
        r = Path(r)
        if _inside(v, r) or _inside(r, v):
            raise VerifierError("verifier_inside_editable", {"verifier": str(v), "root": str(r)})


def build_manifest(verifier_dir) -> dict:
    d = Path(verifier_dir)
    return {str(p.relative_to(d)).replace(os.sep, "/"): _sha(p) for p in _files(d)}


def seal(verifier_dir, manifest_path, editable_roots: Iterable = ()) -> dict:
    """Calcula y guarda el manifiesto (fuera de la verificación y de lo editable) y quita permisos de escritura/lectura reservada."""
    d, mp = Path(verifier_dir), Path(manifest_path)
    assert_outside(d, editable_roots)
    if _inside(mp, d) or any(_inside(mp, Path(r)) for r in editable_roots):
        raise VerifierError("manifest_in_writable_area", str(mp))
    man = build_manifest(d)
    mp.parent.mkdir(parents=True, exist_ok=True)
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(mp, man, sort_keys=True, indent=1)
    for p in _files(d):
        try:
            held = (d / HELDOUT_DIR) in p.parents
            os.chmod(p, 0o400 if held else 0o444)
        except OSError:
            pass
    for p in sorted([d, *[x for x in d.rglob("*") if x.is_dir()]], reverse=True):
        try:
            os.chmod(p, 0o500 if p == d / HELDOUT_DIR else 0o555)
        except OSError:
            pass
    return man


def verify_manifest(verifier_dir, manifest_path) -> list[str]:
    """Diferencias respecto al manifiesto sellado (vacío = íntegro): cambiados, ausentes y AÑADIDOS."""
    d = Path(verifier_dir)
    try:
        esperado = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["<manifiesto ilegible>"]
    actual = build_manifest(d) if d.is_dir() else {}
    diffs = [f"cambiado:{k}" for k in esperado if k in actual and actual[k] != esperado[k]]
    diffs += [f"ausente:{k}" for k in esperado if k not in actual]
    diffs += [f"añadido:{k}" for k in actual if k not in esperado]
    return sorted(diffs)


def agent_can_read(path, verifier_dir) -> bool:
    """Política para el agente: los datos reservados nunca; el resto de la verificación, lectura sí / escritura no (ver `agent_can_write`)."""
    p, v = Path(path), Path(verifier_dir)
    return not (_inside(p, v / HELDOUT_DIR) or p.resolve() == (v / HELDOUT_DIR).resolve())


def agent_can_write(path, verifier_dir) -> bool:
    return not _inside(Path(path), Path(verifier_dir))


def heldout_is_locked(verifier_dir) -> bool:
    """Los permisos de `heldout/` no dan lectura a grupo/otros (con root o ACL el sistema puede saltárselo: ver `sandbox_args`)."""
    h = Path(verifier_dir) / HELDOUT_DIR
    if not h.exists():
        return True
    bad = stat.S_IRWXG | stat.S_IRWXO
    return all(not (os.stat(p).st_mode & bad) for p in [h, *_files(h)])


def sandbox_args(verifier_dir) -> list[str]:
    """Argumentos de bwrap para el agente: verificación de solo lectura y `heldout/` oculto. NO está cableado en esta tarea."""
    v = str(Path(verifier_dir))
    return ["--ro-bind", v, v, "--tmpfs", str(Path(v) / HELDOUT_DIR)]


def evaluate_candidate(candidate: dict, *, verifier_dir, manifest_path, editable_roots: Iterable, observed_failures: dict,
                       run_eval: Callable[[Path], dict]) -> dict:
    """candidate = {"changed_paths": [...], "failure_trace_id": str, "added_tests": [...] (no cuentan)}.
    `observed_failures` = {trace_id: texto} registrado por el entorno. `run_eval(verifier_dir) -> {"passed": bool, ...}`."""
    v = Path(verifier_dir)

    def rech(code, detail=None):
        return {"accepted": False, "reason": code, "detail": detail}

    try:
        assert_outside(v, editable_roots)
    except VerifierError as e:
        return rech(e.code, e.detail)
    previo = verify_manifest(v, manifest_path)
    if previo:
        return rech("verifier_tampered_before", previo)
    tocadas = [p for p in candidate.get("changed_paths", []) if _inside(Path(p), v)]
    if tocadas:
        return rech("candidate_touches_verifier", tocadas)
    tid = candidate.get("failure_trace_id")
    if not tid or not str(observed_failures.get(tid, "")).strip():
        return rech("missing_failure_trace")
    res = run_eval(v)
    despues = verify_manifest(v, manifest_path)
    if despues:
        return rech("verifier_tampered_during", despues)
    return {"accepted": bool(res.get("passed")), "reason": "ok" if res.get("passed") else "eval_failed",
            "evidence": {"source": "verifier", "trace": tid, "eval": res,
                         "ignored_agent_tests": list(candidate.get("added_tests", []))}}
