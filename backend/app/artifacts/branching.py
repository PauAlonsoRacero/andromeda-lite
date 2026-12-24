"""branching.py — ART2-030: ramas de artefacto ligadas a ramas de conversación, con procedencia.

Al ramificar una conversación se BIFURCAN (copia independiente, id nuevo) los artefactos tocados desde ese punto. La copia nace en revisión 1 con
el contenido de la revisión elegida y un sidecar `provenance.json` {forked_from:{id, revision, sha256}, branch:{conversation, message, index}}.
El original solo recibe una anotación `branches[]` en SU sidecar (nunca cambia su contenido ni su revisión). Idempotente por (conversación, rama, id).
"""
from __future__ import annotations

import re
import time

from app.artifacts import provenance as _prov
from app.artifacts.store import ArtifactStore

_ID = re.compile(r"^[a-f0-9]{12}$")
_CONV = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
MAX_FORK = 20


class BranchError(ValueError):
    pass


def fork(store: ArtifactStore, aid: str, *, conversation: str, message: str = "", index: int = 0, revision: int | None = None, actor: str = "branch") -> dict:
    """Bifurca UN artefacto. Devuelve {id, forked_from, reused}. `revision` = punto de la rama (por defecto, la actual)."""
    if not _CONV.match(str(conversation or "")):
        raise BranchError("conversación no válida")
    src = store.get(aid)
    rev = src["revision"] if revision is None else int(revision)
    if not 1 <= rev <= src["revision"]:
        raise BranchError("revisión fuera de rango")
    key = {"conversation": conversation, "message": str(message)[:80], "index": int(index)}
    for ch in _prov.read(store, aid).get("branches", []):
        if ch.get("key") == key and ch.get("revision") == rev:
            try:
                store.get(ch["id"])
                return {"id": ch["id"], "forked_from": {"id": aid, "revision": rev}, "reused": True}
            except Exception:                                                                      # noqa: BLE001 — la copia ya no existe: se vuelve a bifurcar
                break
    content = src["content"] if rev == src["revision"] else store.revision_content(aid, rev)
    new = store.create(src["type"], f"{src['title']} (rama {int(index) + 1})"[:120], content, actor=actor)
    _prov.write(store, new["id"], {"forked_from": {"id": aid, "revision": rev, "sha256": store.content_hash(content)}, "branch": key, "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    p = _prov.read(store, aid)
    p.setdefault("branches", []).append({"id": new["id"], "key": key, "revision": rev})
    p["branches"] = p["branches"][-200:]
    _prov.write(store, aid, p)
    return {"id": new["id"], "forked_from": {"id": aid, "revision": rev}, "reused": False}


def fork_many(store: ArtifactStore, ids: list, *, conversation: str, message: str = "", index: int = 0) -> dict:
    """Bifurca los artefactos tocados. Los ids no válidos o inexistentes se informan en `skipped` sin abortar el resto."""
    if not isinstance(ids, list):
        raise BranchError("«ids» debe ser una lista")
    if not _CONV.match(str(conversation or "")):
        raise BranchError("conversación no válida")
    mapping, skipped = {}, []
    for aid in list(dict.fromkeys(str(i) for i in ids))[:MAX_FORK]:
        if not _ID.match(aid):
            skipped.append({"id": aid[:20], "reason": "id no válido"})
            continue
        try:
            mapping[aid] = fork(store, aid, conversation=conversation, message=message, index=index)["id"]
        except Exception as exc:                                                                   # noqa: BLE001
            skipped.append({"id": aid, "reason": str(exc)[:120]})
    return {"mapping": mapping, "skipped": skipped}


def lineage(store: ArtifactStore, aid: str) -> dict:
    p = _prov.read(store, aid)
    return {"id": aid, "forked_from": p.get("forked_from"), "branch": p.get("branch"), "branches": p.get("branches", [])}
