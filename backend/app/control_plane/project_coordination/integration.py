"""core/coordinator/integration.py — PMN-014: conflictos y aceptación humana ANTES de integrar trabajo.

  · Leases por recursos: la exclusión ya la impone `TaskRepository.claim` (recursos propios solapados ⇒ la segunda tarea espera) y
    `mas_claims`/`TaskWorkspace` (escritura solo en lo propio). Aquí solo se EXPONE (`resource_conflicts`) y se muestra en el tablero.
  · Propuesta de cambio (`propose_change`): diff contra la revisión BASE (huella del archivo cuando el worker lo leyó). No escribe nada.
  · Diff stale: si el archivo cambió desde la base (cambio manual u otro worker) la propuesta es `stale` y NO se aplica; `rebase` intenta
    una fusión de 3 vías por líneas y se rechaza si los cambios se pisan.
  · Aplicar exige PERSONA por canal de interfaz; fuera del alcance propio de la tarea (o en rutas de configuración sensibles) exige
    confirmación explícita aparte. `.git/` jamás. Solo se escribe el archivo (con copia previa): no se ejecuta NADA — ni hooks, ni
    configuración del repo, ni git. Deshacer restaura la copia si el archivo sigue siendo el que se escribió.
  · Sin git: la copia previa vive en el almacén del coordinador; funciona con carpetas que no son repositorios.
"""
from __future__ import annotations

import difflib
import hashlib
import os
from pathlib import Path

from app.agent.mas_integrator import _safe_rel, _within
from app.agent.mas_plan import HUMAN_CHANNELS
from app.agent.mas_tasks import _overlap
from app.control_plane.project_coordination.coordinator import CoordinatorError, NotHuman
from app.core.workspace import WorkspaceError, _resolve_inside

MAX_BYTES = 1_000_000
SENSITIVE_PREFIXES = (".husky/", ".githooks/", ".andromeda/", ".vscode/", ".github/workflows/", ".idea/")
SENSITIVE_NAMES = {"pre-commit", "post-commit", "makefile", "package.json", "pyproject.toml", "setup.py", "conftest.py", ".envrc", "tox.ini"}


class IntegrationError(CoordinatorError):
    pass


def _sha(b: bytes | None) -> str:
    return "absent" if b is None else hashlib.sha256(b).hexdigest()[:16]


def _read(root: Path, rel: str) -> tuple[Path, bytes | None]:
    try:
        p = _resolve_inside(Path(root), rel)
    except WorkspaceError as exc:
        raise IntegrationError(str(exc)) from exc
    if p.is_symlink():
        raise IntegrationError("destino con enlace simbólico")
    return p, (p.read_bytes() if p.is_file() else None)


def _check_rel(rel: str) -> str:
    try:
        r = _safe_rel(rel)
    except Exception as exc:                                              # noqa: BLE001
        raise IntegrationError(str(exc)) from exc
    low = r.lower()
    if low == ".git" or low.startswith(".git/") or "/.git/" in low:
        raise IntegrationError("nunca se integra dentro de .git")
    return r


def _sensitive(rel: str) -> bool:
    low = rel.lower()
    return low.startswith(SENSITIVE_PREFIXES) or low.rsplit("/", 1)[-1] in SENSITIVE_NAMES


def resource_conflicts(co, pid: str) -> list[dict]:
    """Pares de tareas abiertas del proyecto cuyos recursos propios se solapan: no pueden editar a la vez (se serializan)."""
    abiertas = [t for t in co.store.task_list(pid) if t["state"] == "active" and co.repo.get(t["id"])["status"] not in ("integrated", "cancelled", "failed")]
    out = []
    for i, a in enumerate(abiertas):
        for b in abiertas[i + 1:]:
            if a["owned"] and b["owned"] and _overlap(a["owned"], b["owned"]):
                out.append({"a": a["id"], "b": b["id"], "resources": sorted(set(map(str, a["owned"])) & set(map(str, b["owned"]))) or "carpeta contenida"})
    return out


def merge3(base: str, mine: str, theirs: str) -> tuple[str | None, list]:
    """Fusión de 3 vías por líneas. (texto, []) o (None, conflictos)."""
    b, m, t = base.splitlines(keepends=True), mine.splitlines(keepends=True), theirs.splitlines(keepends=True)

    def edits(x):
        return [(i1, i2, tuple(x[j1:j2])) for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, b, x, autojunk=False).get_opcodes() if tag != "equal"]
    em, et = edits(m), edits(t)
    conflicts = []
    for a in em:
        for c in et:
            if a == c:
                continue
            if (a[0] < c[1] and c[0] < a[1]) or (a[0] == a[1] == c[0] == c[1]) or (a[0] == c[0] and a[0] == a[1]) or (a[0] == c[0] and c[0] == c[1]):
                conflicts.append({"base_lines": [min(a[0], c[0]), max(a[1], c[1])]})
    if conflicts:
        return None, conflicts
    allr = sorted({*em, *et}, key=lambda e: (e[0], e[1]))
    out, pos = [], 0
    for i1, i2, rep in allr:
        out += b[pos:i1] + list(rep)
        pos = i2
    return "".join(out + b[pos:]), []


def propose_change(co, task_id: str, rel: str, new_text: str, *, root) -> dict:
    t = co.store.task_get(task_id)
    if t is None or t["state"] != "active":
        raise IntegrationError("tarea no activa")
    r = _check_rel(rel)
    if not isinstance(new_text, str) or len(new_text.encode("utf-8", "ignore")) > MAX_BYTES:
        raise IntegrationError("contenido no válido o demasiado grande")
    _, cur = _read(root, r)
    base_text = cur.decode("utf-8", "replace") if cur is not None else ""
    pid = hashlib.sha256(f"{task_id}\x00{r}\x00{_sha(cur)}\x00{_sha(new_text.encode())}".encode()).hexdigest()[:14]
    diff = "".join(difflib.unified_diff(base_text.splitlines(True), new_text.splitlines(True), f"a/{r}", f"b/{r}"))
    outside = not _within(r, t["owned"]) or _sensitive(r)
    with co.store.lock, co.store.db:
        co.store.db.execute("INSERT OR IGNORE INTO proposals(id,task_id,project_id,rel,base_hash,base_text,new_text,new_hash,diff,status,outside_scope,created) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (pid, task_id, t["project_id"], r, _sha(cur), base_text, new_text, _sha(new_text.encode()),
                                                               diff[:200_000], "proposed", int(outside), co.store.clock()))
    return get_proposal(co, pid, root=root)


_PCOLS = ("id", "task_id", "project_id", "rel", "base_hash", "base_text", "new_text", "new_hash", "diff", "status", "reason", "outside_scope", "backup",
          "backup_exists", "created", "decided", "decided_by")


def _row(co, pid):
    with co.store.lock:
        r = co.store.db.execute(f"SELECT {','.join(_PCOLS)} FROM proposals WHERE id=?", (pid,)).fetchone()    # nosec B608 — constante
    return None if r is None else dict(zip(_PCOLS, r, strict=True))


def get_proposal(co, pid: str, *, root=None) -> dict:
    r = _row(co, pid)
    if r is None:
        raise IntegrationError("propuesta desconocida")
    out = {k: r[k] for k in ("id", "task_id", "project_id", "rel", "base_hash", "new_hash", "diff", "status", "reason", "decided_by")}
    out["outside_scope"] = bool(r["outside_scope"])
    if root is not None and r["status"] == "proposed":
        _, cur = _read(root, r["rel"])
        out["stale"] = _sha(cur) != r["base_hash"]
    return out


def list_proposals(co, task_id: str | None = None) -> list[dict]:
    with co.store.lock:
        q = "SELECT id FROM proposals" + (" WHERE task_id=?" if task_id else "") + " ORDER BY created"  # nosec B608 (solo la cláusula es dinámica; el valor va por "?")
        ids = [x[0] for x in co.store.db.execute(q, (task_id,) if task_id else ())]
    return [get_proposal(co, i) for i in ids]


def _set(co, pid: str, **f) -> None:
    with co.store.lock, co.store.db:
        co.store.db.execute(f"UPDATE proposals SET {','.join(k + '=?' for k in f)} WHERE id=?", (*f.values(), pid))   # nosec B608 — claves internas


def rebase(co, pid: str, *, root) -> dict:
    """Reaplica la propuesta sobre la revisión ACTUAL. Si los cambios no se pisan, la propuesta pasa a la nueva base; si no, `conflict`."""
    r = _row(co, pid)
    if r is None or r["status"] != "proposed":
        raise IntegrationError("no hay propuesta pendiente")
    _, cur = _read(root, r["rel"])
    if _sha(cur) == r["base_hash"]:
        return {"rebased": False, "reason": "ya está sobre la revisión actual"}
    merged, conf = merge3(r["base_text"] or "", r["new_text"], cur.decode("utf-8", "replace") if cur is not None else "")
    if merged is None:
        _set(co, pid, status="conflict", reason="los cambios se pisan con una edición posterior")
        return {"rebased": False, "conflicts": conf}
    cur_text = cur.decode("utf-8", "replace") if cur is not None else ""
    diff = "".join(difflib.unified_diff(cur_text.splitlines(True), merged.splitlines(True), f"a/{r['rel']}", f"b/{r['rel']}"))
    _set(co, pid, base_hash=_sha(cur), base_text=cur_text, new_text=merged, new_hash=_sha(merged.encode()), diff=diff[:200_000], reason="rebase")
    return {"rebased": True, "proposal": get_proposal(co, pid, root=root)}


def apply_proposal(co, pid: str, *, root, approved_by: str, via: str, confirm_outside_scope: bool = False) -> dict:
    if approved_by != "human" or via not in HUMAN_CHANNELS:
        raise NotHuman("integrar cambios solo lo aprueba una persona desde la interfaz")
    r = _row(co, pid)
    if r is None:
        raise IntegrationError("propuesta desconocida")
    if r["status"] == "applied":
        return {"applied": False, "reason": "ya aplicada"}                         # idempotente: una sola escritura
    if r["status"] != "proposed":
        return {"applied": False, "reason": f"la propuesta está {r['status']}"}
    if r["outside_scope"] and not confirm_outside_scope:
        return {"applied": False, "reason": "fuera del alcance de la tarea o ruta de configuración sensible: requiere confirmación explícita"}
    p, cur = _read(root, r["rel"])
    if _sha(cur) != r["base_hash"]:
        _set(co, pid, status="stale", reason="el archivo cambió desde la base")
        return {"applied": False, "reason": "diff obsoleto: el archivo cambió desde la base (usa rebase o repropón)"}
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp-int")
    tmp.write_bytes(r["new_text"].encode("utf-8"))
    os.replace(tmp, p)                                                           # solo escribir: nada se ejecuta
    _set(co, pid, status="applied", decided_by=approved_by, decided=co.store.clock(), backup=r["base_text"], backup_exists=int(cur is not None))
    return {"applied": True, "rel": r["rel"], "new_hash": r["new_hash"]}


def undo_proposal(co, pid: str, *, root, approved_by: str, via: str) -> dict:
    if approved_by != "human" or via not in HUMAN_CHANNELS:
        raise NotHuman("deshacer lo integrado lo decide una persona desde la interfaz")
    r = _row(co, pid)
    if r is None or r["status"] != "applied":
        return {"undone": False, "reason": "no hay nada aplicado que deshacer"}
    p, cur = _read(root, r["rel"])
    if _sha(cur) != r["new_hash"]:
        return {"undone": False, "reason": "el archivo cambió después de integrar: no se pisa"}
    if r["backup_exists"]:
        p.write_bytes((r["backup"] or "").encode("utf-8"))
    else:
        p.unlink(missing_ok=True)
    _set(co, pid, status="undone")
    return {"undone": True}


def reject_proposal(co, pid: str, *, approved_by: str, via: str) -> dict:
    if approved_by != "human" or via not in HUMAN_CHANNELS:
        raise NotHuman("solo una persona rechaza una propuesta")
    r = _row(co, pid)
    if r is None or r["status"] not in ("proposed", "stale", "conflict"):
        return {"rejected": False}
    _set(co, pid, status="rejected", decided_by=approved_by)
    return {"rejected": True}
