"""store.py — almacén de artefactos: `artifact.json` por carpeta, historial por revisión, conflictos y assets.

Revisión: cada cambio sube `revision` en 1. Un parche con `base_revision` vieja se rebasa solo si no toca lo mismo que lo ocurrido
desde entonces; si se pisa, NO se pierde nada: el parche queda guardado como conflicto y el estado actual no cambia hasta resolverlo
(`resolve`: «mine» lo aplica sobre lo actual, «theirs» lo descarta). Todo queda en el historial.

Concurrencia (ART2-005): toda escritura toma el bloqueo del artefacto (`locking.artifact_lock`: RLock de proceso + fichero), así que da
igual cuántas instancias de `ArtifactStore`, hilos o procesos escriban: N parches con la misma base producen N revisiones o conflictos.
Historial (ART2-020/027): instantánea cada SNAP_EVERY revisiones y deltas entre medias (ver `lifecycle`); las filas ya escritas no se
reescriben. Listado por índice regenerable (`index`), `project_id` opcional, papelera con restaurar/purgar y assets con hash+dedup."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import threading  # noqa: F401  (compatibilidad: otros módulos importan threading desde aquí en pruebas antiguas)
import time
import uuid
from pathlib import Path

from app.artifacts import assets as _assets
from app.artifacts import contract as _contract
from app.artifacts import index as _index
from app.artifacts import kinds as _types
from app.artifacts import lifecycle as _life
from app.artifacts import patch as _patch
from app.artifacts.locking import LockTimeout, artifact_lock, forget as _forget_lock
from app.data.version_store import atomic_write

SCHEMA_VERSION = 1
MAX_ASSET = _assets.MAX_ASSET
MAX_ASSETS = _assets.MAX_ASSETS
_ID = re.compile(r"^[a-f0-9]{12}$")
_ASSET = _assets.NAME_RE
_PROJECT = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
ASSET_MIME = dict(_assets.MIME)


class ArtifactError(ValueError):
    pass


def _bad_patch(fn, *args):
    """Un parche mal formado (clave que falta, tipo inesperado…) que hace tropezar a un Kind es una petición inválida, no un fallo del servidor:
    se convierte en ArtifactError (4xx) con un mensaje claro. No se guarda nada (el contenido original no se toca)."""
    try:
        return fn(*args)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ArtifactError(f"parche no válido para este tipo de artefacto ({type(exc).__name__}: {str(exc)[:120]})") from exc


class NotFound(ArtifactError):
    pass


class Conflict(ArtifactError):
    def __init__(self, conflict_id: str, current: dict, paths: list[list[str]]):
        super().__init__("el artefacto cambió en esas mismas partes: revisa el conflicto")
        self.conflict_id, self.current, self.paths = conflict_id, current, paths


MAX_UNDO = 100                                                 # pasos de Deshacer que se recuerdan (el historial completo sigue en disco)


def _finite(content) -> None:
    try:
        _contract.finite(content)
    except ValueError as exc:
        raise ArtifactError(str(exc)) from exc


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _project(pid) -> str | None:
    if pid is None or pid == "":
        return None
    if not isinstance(pid, str) or not _PROJECT.match(pid):
        raise ArtifactError("project_id no válido (letras, cifras, «_» y «-», hasta 64)")
    return pid


class ArtifactStore:
    def __init__(self, directory: str | Path):
        self.dir = Path(directory)
        self._changed: set[str] = set()

    # ── bloqueo ──
    @contextlib.contextmanager
    def _locked(self, aid: str):
        self._d(aid)                                          # valida el id antes de crear ficheros de bloqueo
        try:
            with artifact_lock(self.dir, aid):
                yield
        except LockTimeout as exc:
            raise ArtifactError(f"{exc}: reintenta en unos segundos") from exc
        if aid in self._changed:                              # ya sin bloqueo: los trabajos que usan esta hoja o este panel toman el suyo
            self._changed.discard(aid)
            from app.artifacts import project_sync
            project_sync.on_source(self, aid)

    # ── rutas ──
    def _d(self, aid: str) -> Path:
        if not _ID.match(str(aid or "")):
            raise NotFound("artefacto no encontrado")
        return self.dir / aid

    def folder(self, aid: str) -> Path:
        """Carpeta del artefacto (assets y resultados), para quien lo dibuja o lo exporta."""
        return self._d(aid)

    def _load(self, aid: str) -> dict:
        f = self._d(aid) / "artifact.json"
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise NotFound("artefacto no encontrado") from exc

    def _save(self, art: dict) -> None:
        atomic_write(self._d(art["id"]) / "artifact.json", json.dumps(art, ensure_ascii=False).encode("utf-8"))

    # ── historial ──
    def _write_row(self, aid: str, rev: int, row: dict, current_rev: int) -> None:
        """Una fila de historial se crea una vez: si ya existe y es de una revisión ya confirmada NO se reescribe (una instantánea nunca se
        pierde). Una fila de revisión posterior a la confirmada es huérfana de un cierre interrumpido y se sustituye."""
        f = self._d(aid) / "history" / f"{rev:06d}.json"
        if rev <= current_rev and f.exists():
            raise ArtifactError(f"la revisión {rev} ya existe en el historial: no se reescribe")
        atomic_write(f, json.dumps(row, ensure_ascii=False).encode("utf-8"))

    def _commit(self, prev: dict | None, art: dict, actor: str, paths: list[list[str]], note: str = "", *, coalesce: bool = False,
                coalescable: bool = False, nav: tuple[list[int], list[int]] | None = None) -> dict:
        """Escribe la fila de historial de `art` (revisión nueva) y después `artifact.json`. Orden: fila → artefacto, para que un corte
        deje una fila huérfana (inofensiva) y nunca una revisión sin fila."""
        rev = art["revision"]
        now = time.time()
        old_hist = (prev or {}).get("hist") or {}
        last_snap = int(old_hist.get("snap") or (prev["revision"] if prev else 0))
        row = {"revision": rev, "ts": art["updated"], "t": round(now, 3), "actor": actor, "title": art["title"],
               "paths": ["/" + "/".join(p) for p in paths], "note": note}
        delta = _life.make_delta(prev["content"], art["content"]) if prev else None
        size = len(json.dumps(art["content"], ensure_ascii=False))
        if _life.wants_snapshot(rev, last_snap, delta, size):
            row["content"] = art["content"]
            snap = rev
        else:
            row["delta"] = delta
            snap = last_snap
        head = _life.coalesce_into(old_hist, actor, now, rev) if (coalesce and coalescable and prev) else None
        if head is not None:
            row["group"] = head
        art["hist"] = {"snap": snap, "t": round(now, 3), "actor": actor, "c": bool(coalescable),
                       "group": head, "gt": old_hist.get("gt", now) if head is not None else now,
                       "ge": (int(old_hist.get("ge", 1)) + 1) if head is not None else 1}
        if nav is None:
            back, fwd = self._nav(prev) if prev else ([], [])
            if prev and actor != "system" and art["content"] != prev["content"]:      # el título y las migraciones no son un paso de Deshacer
                back, fwd = back if head is not None else [*back, prev["revision"]], []
            nav = back, fwd
        art["hist"].update(back=nav[0][-MAX_UNDO:], fwd=nav[1][-MAX_UNDO:])
        self._write_row(art["id"], rev, row, prev["revision"] if prev else 0)
        self._save(art)
        if art["type"] == "sheet" and prev and art["content"] != prev["content"]:
            self._changed.add(art["id"])                          # los trabajos enlazados se ponen al día al soltar el bloqueo
        return art

    def _nav(self, art: dict) -> tuple[list[int], list[int]]:
        """Revisiones a las que se puede volver (Deshacer) y avanzar (Rehacer). Un artefacto anterior a la 1.2 no las tiene: se
        deducen de las últimas filas del historial, una por grupo de ediciones."""
        h = art.get("hist") or {}
        if isinstance(h.get("back"), list):
            return list(h["back"]), list(h.get("fwd") or [])
        back = []
        for rev in range(max(2, art["revision"] - MAX_UNDO + 1), art["revision"] + 1):
            row = self._raw_row(art["id"], rev)
            if row and row.get("group") in (None, rev) and row.get("note") != "título" and row.get("actor") != "system":
                back.append(rev - 1)
        return back, []

    def step(self, aid: str, direction: str, base_revision: int | None = None) -> dict:
        """Deshacer («undo») o Rehacer («redo») UN paso, de quien sea (persona, asistente o utilidad), como una revisión NUEVA: el
        historial no se reescribe. Con `base_revision` vieja no se hace nada: se devuelve conflicto para que la vista se ponga al día."""
        if direction not in ("undo", "redo"):
            raise ArtifactError("usa undo o redo")
        with self._locked(aid):
            art = self._load(aid)
            if base_revision is not None and base_revision != art["revision"]:
                raise Conflict("", art, [[]])
            back, fwd = self._nav(art)
            origen, otro = (back, fwd) if direction == "undo" else (fwd, back)
            if not origen:
                raise ArtifactError("no hay nada que deshacer" if direction == "undo" else "no hay nada que rehacer")
            target = origen.pop()
            otro.append(art["revision"])
            content = self.revision_content(aid, target)
            if art["type"] == "docs":                              # la revisión puede ser anterior a los ids de bloque
                from app.artifacts.kinds import docs as _docs
                if _docs.has_ids(art["content"]["blocks"]) and not _docs.has_ids(content["blocks"]):
                    content = {**content, "blocks": _docs.reassign_ids(art["content"]["blocks"], content["blocks"])}
            content = _types.get(art["type"]).validate(content)
            nxt = dict(art, content=content, revision=art["revision"] + 1, updated=_now())
            return self._commit(art, nxt, "user", [[]], f"{'deshacer' if direction == 'undo' else 'rehacer'}: contenido de la revisión {target}",
                                nav=(back, fwd))

    def _raw_row(self, aid: str, rev: int) -> dict:
        try:
            return json.loads((self._d(aid) / "history" / f"{rev:06d}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _content_at(self, aid: str, rev: int):
        """Contenido de la revisión `rev`: instantánea más cercana hacia atrás + los deltas siguientes. None si falta algún eslabón."""
        chain: list[list[dict]] = []
        r = rev
        while r >= 1:
            row = self._raw_row(aid, r)
            if not row:
                return None
            if "content" in row:
                base = row["content"]
                for d in reversed(chain):
                    try:
                        base = _life.apply_delta(base, d)
                    except (KeyError, IndexError, TypeError):
                        return None
                return base
            chain.append(row.get("delta") or [])
            r -= 1
        return None

    def _history_row(self, aid: str, rev: int) -> dict:
        """La fila de la revisión con `content` SIEMPRE presente (reconstruido si se guardó como delta): contrato de siempre."""
        row = self._raw_row(aid, rev)
        if row and "content" not in row:
            content = self._content_at(aid, rev)
            if content is None:
                return {}
            row = dict(row, content=content)
        return row

    # ── API ──
    def create(self, type_: str, title: str, content: dict | None = None, *, template: str | None = None, actor: str = "user",
               project_id: str | None = None) -> dict:
        t = _types.get(type_)
        if content is None:
            content = t.template(template)
        title = " ".join(str(title or t.label).split())[:120] or t.label
        _finite(content)
        content = t.validate(t.prepare(content))
        pid = _project(project_id)
        aid = uuid.uuid4().hex[:12]
        art = {"schema": SCHEMA_VERSION, "id": aid, "type": type_, "title": title, "revision": 1, "created": _now(), "updated": _now(),
               "untrusted": True, "content": content, "assets": []}
        if pid:
            art["project_id"] = pid
        with self._locked(aid):
            self._commit(None, art, actor, [[]], "creado")
        return art

    def get(self, aid: str) -> dict:
        return self._load(aid)

    def cover(self, aid: str) -> dict:
        """Portada acotada para la galería. No incluye HTML, adjuntos ni historial."""
        path = self._d(aid) / "artifact.json"
        try:
            with path.open("rb") as src:
                raw = src.read(256 * 1024 + 1)
            if len(raw) > 256 * 1024:
                return {"lines": []}
            art = json.loads(raw)
        except (ValueError, OSError) as exc:
            raise NotFound("artefacto no disponible") from exc
        c = art["content"]
        key = art["type"]
        lines = []
        if key == "slides" and c.get("slides"):
            first = c["slides"][0]
            lines = [first.get("title"), first.get("subtitle"), *first.get("bullets", [])[:3]]
        elif key in ("docs", "whiteboard"):
            items = c.get("blocks" if key == "docs" else "nodes", [])
            lines = [item.get("text") for item in items[:6]]
        elif key == "design" and c.get("artboards"):
            lines = [item.get("text") for item in c["artboards"][0].get("layers", [])[:20] if item.get("type") == "text"]
        return {"lines": [v[:110] for v in lines if isinstance(v, str) and v.strip()][:4]}

    def list(self, project_id: str | None = None, *, unassigned: bool = False) -> list[dict]:
        """Índice (sin abrir contenidos). `project_id` filtra por proyecto; `unassigned=True`, los que no tienen."""
        out = []
        for e in _index.entries(self.dir).values():
            if project_id is not None and e.get("project_id") != project_id:
                continue
            if unassigned and e.get("project_id"):
                continue
            row = {k: e.get(k) for k in _index.FIELDS}
            if e.get("project_id"):
                row["project_id"] = e["project_id"]
            out.append(row)
        return sorted(out, key=lambda a: (a["updated"] or "", a["id"]), reverse=True)

    def set_project(self, aid: str, project_id: str | None) -> dict:
        pid = _project(project_id)
        with self._locked(aid):
            art = self._load(aid)
            if pid:
                art["project_id"] = pid
            else:
                art.pop("project_id", None)
            self._save(art)
            return art

    # ── papelera ──
    def trash(self, aid: str) -> dict:
        """Borrar desde la UI = mover a «_papelera/» (recuperable con `trash_restore`; la lista ya no lo muestra)."""
        with self._locked(aid):
            art = self._load(aid)
            key = f"{aid}-{int(time.time())}"
            dst = _life.trash_dir(self.dir) / key
            dst.parent.mkdir(parents=True, exist_ok=True)
            n = 0
            while dst.exists():                              # dos borrados en el mismo segundo (restaurar y volver a borrar)
                n += 1
                dst = dst.with_name(f"{aid}-{int(time.time()) + n}")
            self._d(aid).rename(dst)
            return {"id": aid, "title": art["title"], "trashed": True, "trash_key": dst.name}

    def trash_list(self, limit: int = 500) -> list[dict]:
        out = []
        for aid, ts, p in _life.trash_entries(self.dir)[:limit]:
            try:
                a = json.loads((p / "artifact.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                a = {}
            out.append({"id": aid, "title": a.get("title", ""), "type": a.get("type", ""), "revision": a.get("revision"),
                        "trashed_at": ts, "trash_key": p.name, "project_id": a.get("project_id")})
        return out

    def trash_restore(self, aid: str) -> dict:
        """Devuelve a la lista la copia más reciente de la papelera (con su historial y assets)."""
        with self._locked(aid):
            found = [e for e in _life.trash_entries(self.dir) if e[0] == aid]
            if not found:
                raise NotFound("no hay nada en la papelera con ese id")
            if self._d(aid).exists():
                raise ArtifactError("ya existe un artefacto con ese id: no se pisa")
            found[0][2].rename(self._d(aid))
            a = self._load(aid)
            return {"id": aid, "title": a["title"], "type": a["type"], "revision": a["revision"], "restored": True}

    def trash_purge(self, aid: str | None = None, *, older_than_days: float | None = None) -> dict:
        """Borrado DEFINITIVO de la papelera: un id, o todo lo anterior a `older_than_days` (retención). Elimina historial, conflictos,
        assets y derivados (data_cache.json…). Sin argumentos no borra nada."""
        if aid is None and older_than_days is None:
            raise ArtifactError("indica un id o older_than_days")
        if aid is not None:
            self._d(aid)
            victims = [e for e in _life.trash_entries(self.dir) if e[0] == aid]
        else:
            victims = _life.expired(self.dir, float(older_than_days))
        freed, ids = 0, []
        for vid, _ts, p in victims:
            with self._locked(vid):
                freed += _life.purge_dir(p)
                ids.append(vid)
            if not self._d(vid).exists():
                _forget_lock(self.dir, vid)
        return {"purged": sorted(set(ids)), "count": len(ids), "bytes": freed}

    def delete_permanently(self, aid: str) -> dict:
        """Borrado completo en un paso: papelera + purga (historial, assets y derivados incluidos)."""
        self.trash(aid)
        return self.trash_purge(aid)

    def delete_for_test(self, aid: str) -> None:       # solo pruebas
        shutil.rmtree(self._d(aid), ignore_errors=True)

    def rebuild_index(self) -> int:
        return len(_index.rebuild(self.dir))

    # ── edición ──
    def _apply(self, art: dict, ops: list[dict], actor: str, note: str = "", *, coalesce: bool = False) -> dict:
        t = _types.get(art["type"])
        ops2 = _bad_patch(_contract.expand, art["type"], art["content"], ops)
        new = _bad_patch(_patch.apply_ops, art["content"], ops2)
        _finite(new)
        new = _bad_patch(t.validate, new)
        if art["type"] == "slides" and any(str(sl.get("image") or "").startswith("data:") for sl in new.get("slides", []) if isinstance(sl, dict)):
            from app.artifacts.kinds import slides as _slides                    # ART2-014: una imagen en data URI pasa a ser un activo con hash
            try:
                new, _n = _slides.externalize_images(new, lambda n, b: self.add_asset(art["id"], n, b))
            except ValueError as exc:
                if isinstance(exc, ArtifactError):
                    raise
                raise ArtifactError(str(exc)) from exc
            new = _bad_patch(t.validate, new)
            art = dict(self._load(art["id"]))                                    # add_asset guardó la lista de activos: no pisarla
        nxt = dict(art, content=new, revision=art["revision"] + 1, updated=_now())
        return self._commit(art, nxt, actor, _patch.touched(ops2), note, coalesce=coalesce, coalescable=True)

    def patch(self, aid: str, base_revision: int, ops: list[dict], *, actor: str = "agent", coalesce: bool = False) -> dict:
        """`coalesce=True` (ediciones de campo de la UI): si la edición anterior es del mismo actor y de hace pocos segundos, la nueva
        revisión se guarda como parte de ese grupo y el historial visible muestra una sola entrada (ver `history`)."""
        with self._locked(aid):
            art = self._load(aid)
            if not isinstance(base_revision, int) or base_revision < 1 or base_revision > art["revision"]:
                raise ArtifactError(f"revisión base no válida (la actual es {art['revision']})")
            mine = _patch.touched(_bad_patch(_contract.expand, art["type"], art["content"], ops))
            if base_revision < art["revision"]:
                theirs: list[list[str]] = []
                for rev in range(base_revision + 1, art["revision"] + 1):
                    for p in self._raw_row(aid, rev).get("paths", []):
                        theirs.append(_patch.split_path(p) if p != "/" else [])
                if _patch.overlap(mine, theirs):
                    cid = uuid.uuid4().hex[:8]
                    atomic_write(self._d(aid) / "conflicts" / f"{cid}.json", json.dumps(
                        {"id": cid, "ts": _now(), "actor": actor, "base_revision": base_revision, "ops": ops}, ensure_ascii=False).encode("utf-8"))
                    raise Conflict(cid, art, theirs)
                return self._apply(art, ops, actor, f"rebasado desde la revisión {base_revision}")
            return self._apply(art, ops, actor, coalesce=coalesce)

    def set_title(self, aid: str, title: str, actor: str = "user") -> dict:
        with self._locked(aid):
            art = self._load(aid)
            nxt = dict(art, title=" ".join(str(title).split())[:120] or art["title"], revision=art["revision"] + 1, updated=_now())
            return self._commit(art, nxt, actor, [], "título")

    def conflicts(self, aid: str) -> list[dict]:
        d = self._d(aid) / "conflicts"
        return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(d.glob("*.json"))] if d.exists() else []

    def resolve(self, aid: str, conflict_id: str, choice: str, *, actor: str = "user") -> dict:
        if choice not in ("mine", "theirs"):
            raise ArtifactError("choice debe ser mine o theirs")
        if not re.fullmatch(r"[a-f0-9]{8}", str(conflict_id)):
            raise NotFound("conflicto no encontrado")
        with self._locked(aid):
            art = self._load(aid)
            f = self._d(aid) / "conflicts" / f"{conflict_id}.json"
            if not f.exists():
                raise NotFound("conflicto no encontrado")
            c = json.loads(f.read_text(encoding="utf-8"))
            if choice == "mine":
                art = self._apply(art, c["ops"], actor, f"conflicto {conflict_id}: se aplica el parche propio")
            f.rename(f.with_suffix(".resuelto" if choice == "mine" else ".descartado"))
            return art

    def history(self, aid: str, *, all_revisions: bool = False) -> list[dict]:
        """Filas visibles del historial. Las revisiones agrupadas (`coalesce`) se muestran como UNA entrada —la primera del grupo— con
        `last` (última revisión del grupo, la que se ve) y `edits`; `all_revisions=True` las muestra todas."""
        art = self._load(aid)
        rows: list[dict] = []
        groups: dict[int, dict] = {}
        for rev in range(1, art["revision"] + 1):
            r = self._raw_row(aid, rev)
            if not r:
                continue
            head = r.get("group")
            if head is not None and head != rev and not all_revisions:
                g = groups.get(head)
                if g is not None:
                    g["last"], g["edits"] = rev, g["edits"] + 1
                    g["paths"] = list(dict.fromkeys(g["paths"] + list(r.get("paths") or [])))[:50]
                continue
            row = {k: r.get(k) for k in ("revision", "ts", "actor", "title", "paths", "note")}
            if not all_revisions:
                groups[rev] = row
                row["last"], row["edits"] = rev, 1
            rows.append(row)
        if not all_revisions:
            for row in rows:                                 # las entradas sueltas no cargan campos de grupo
                if row["edits"] == 1:
                    row.pop("last", None)
                    row.pop("edits", None)
        return rows

    def revision_content(self, aid: str, rev: int) -> dict:
        c = self._content_at(aid, rev) if isinstance(rev, int) and rev >= 1 else None
        if c is None:
            raise NotFound("revisión no encontrada")
        return c

    def restore(self, aid: str, rev: int, *, actor: str = "user") -> dict:
        """Vuelve a una revisión anterior COMO UNA REVISIÓN NUEVA (el historial no se reescribe)."""
        with self._locked(aid):
            art = self._load(aid)
            content = _types.get(art["type"]).validate(self.revision_content(aid, rev))
            nxt = dict(art, content=content, revision=art["revision"] + 1, updated=_now())
            return self._commit(art, nxt, actor, [[]], f"restaurada la revisión {rev}")

    def expand_history(self, aid: str) -> int:
        """Reversión del formato: reescribe como instantánea cada fila delta (para volver a una versión del programa sin deltas).
        Devuelve cuántas filas convirtió. Es la única operación que reescribe filas, y solo les AÑADE el contenido."""
        n = 0
        with self._locked(aid):
            art = self._load(aid)
            for rev in range(1, art["revision"] + 1):
                r = self._raw_row(aid, rev)
                if r and "content" not in r:
                    c = self._content_at(aid, rev)
                    if c is None:
                        continue
                    r = {k: v for k, v in r.items() if k != "delta"}
                    r["content"] = c
                    atomic_write(self._d(aid) / "history" / f"{rev:06d}.json", json.dumps(r, ensure_ascii=False).encode("utf-8"))
                    n += 1
            if art.pop("hist", None) is not None:
                self._save(art)
        return n

    # ── datos derivados (panel de datos) ──
    def save_data_cache(self, aid: str, res: dict) -> None:
        """`data_cache.json` se escribe bajo el bloqueo del artefacto y de forma atómica (ART2-031)."""
        with self._locked(aid):
            self._load(aid)                                   # NotFound si se borró mientras se calculaba
            atomic_write(self._d(aid) / "data_cache.json", json.dumps(res, ensure_ascii=False).encode("utf-8"))
            self._changed.add(aid)

    def load_data_cache(self, aid: str) -> dict:
        f = self._d(aid) / "data_cache.json"
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"updated_at": None, "widgets": []}

    # ── assets ──
    def add_asset(self, aid: str, name: str, data: bytes) -> dict:
        """Un único mecanismo: valida (tipo, firma, SVG con lista blanca), aplica cuotas y guarda con hash. Si ya hay un asset con los
        MISMOS BYTES (otro nombre) no se escribe otra copia: el nuevo nombre es un enlace duro al mismo archivo (copia si el sistema de
        archivos no lo admite) y no cuenta dos veces en las cuotas."""
        try:
            mime = _assets.check(name, data)
        except _assets.AssetError as exc:
            raise ArtifactError(str(exc)) from exc
        digest = hashlib.sha256(data).hexdigest()
        with self._locked(aid):
            art = self._load(aid)
            others = [a for a in art["assets"] if a["name"] != name]
            same = next((a for a in others if a.get("sha256") == digest and (self._d(aid) / "assets" / a["name"]).is_file()), None)
            uniq = {a["sha256"]: int(a.get("size") or 0) for a in others}          # bytes distintos: lo duplicado cuenta una vez
            if same is None:
                uniq[digest] = len(data)
            try:
                proj = art.get("project_id")
                if proj:
                    mine_before = _index.unique_bytes(art)
                    others_proj = _index.project_bytes(self.dir, proj) - mine_before
                    proj_after: int | None = others_proj + sum(uniq.values())
                else:
                    proj_after = None
                _assets.check_quota(len(others) + 1, sum(uniq.values()), proj_after)
            except _assets.AssetError as exc:
                raise ArtifactError(str(exc)) from exc
            dst = self._d(aid) / "assets" / name
            meta = {"name": name, "size": len(data), "sha256": digest, "mime": mime}
            if same is not None:
                meta["dedup_of"] = same.get("dedup_of") or same["name"]
                self._link_or_copy(self._d(aid) / "assets" / same["name"], dst)
            else:
                atomic_write(dst, data)
            art["assets"] = others + [meta]
            self._save(art)
            return meta

    @staticmethod
    def _link_or_copy(src: Path, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(f".{dst.name}.{uuid.uuid4().hex[:6]}.tmp")
        try:
            try:
                os.link(src, tmp)
            except OSError:
                shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
        finally:
            with contextlib.suppress(OSError):
                tmp.unlink()

    def asset_path(self, aid: str, name: str) -> Path:
        if not _ASSET.match(name or ""):
            raise NotFound("asset no encontrado")
        p = self._d(aid) / "assets" / name
        if not p.is_file():
            raise NotFound("asset no encontrado")
        return p

    def export(self, aid: str, fmt: str) -> tuple[bytes, str, str]:
        art = self._load(aid)
        return _types.get(art["type"]).export(art, fmt, self._d(aid))

    # ── manifest verificable (AND-49) ──
    @staticmethod
    def content_hash(content: dict) -> str:
        """sha256 del contenido en JSON canónico (claves ordenadas, sin espacios): estable entre guardados."""
        raw = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def producer(self, aid: str, rev: int) -> str:
        return str(self._raw_row(aid, rev).get("actor") or "desconocido")

    def asset_verified(self, aid: str, name: str) -> tuple[Path, dict, bool]:
        """Ruta del asset, su ficha y si los bytes en disco coinciden con el hash registrado al subirlo."""
        p = self.asset_path(aid, name)
        meta = next((a for a in self._load(aid).get("assets", []) if a.get("name") == name), None)
        if meta is None:
            raise NotFound("asset no encontrado")
        ok = hashlib.sha256(p.read_bytes()).hexdigest() == meta.get("sha256")
        return p, meta, ok

    def manifest(self, aid: str, workspace: str = "") -> dict:
        """Manifest: ID, MIME, hash del contenido, productor (actor de la última revisión), workspace (id opaco, no la ruta) y assets
        con su hash RECALCULADO desde disco (`verified`)."""
        art = self._load(aid)
        raw = json.dumps(art["content"], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        assets = []
        for a in art.get("assets", []):
            try:
                _p, meta, ok = self.asset_verified(aid, a["name"])
            except ArtifactError:
                meta, ok = a, False
            assets.append({"name": meta.get("name"), "mime": meta.get("mime"), "size": meta.get("size"), "sha256": meta.get("sha256"), "verified": ok})
        try:                                                                       # ART2-003: huella de contenido (la hoja aún no tiene mapa de exportación)
            from app.artifacts import export_map as _em
            fp = _em.fingerprint(art["type"], art["content"])
        except Exception:                                                          # noqa: BLE001
            fp = None
        return {"id": art["id"], "type": art["type"], "mime": "application/json", "revision": art["revision"], "size": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(), "producer": self.producer(aid, art["revision"]),
                "workspace": hashlib.sha256(str(workspace).encode("utf-8")).hexdigest()[:12] if workspace else "",
                "created": art.get("created"), "updated": art.get("updated"), "assets": assets, "export_fingerprint": fp}
