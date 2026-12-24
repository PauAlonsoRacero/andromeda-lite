"""Buzones P76 por run (en memoria + archivo mailbox-<run>.json en datos/runs; en incógnito solo memoria)."""
from __future__ import annotations

import re

from app.core.runs.mailbox import Mailbox

_MB: dict[str, Mailbox] = {}
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def mailbox_for(run_id: str, *, incognito: bool = False) -> Mailbox | None:
    if not run_id or not _ID.match(run_id):
        return None
    if run_id not in _MB:
        path = None
        if not incognito:
            from app.platform_support.paths import data_dir as _data_dir
            d = _data_dir() / "runs"
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"mailbox-{run_id}.json"
        _MB[run_id] = Mailbox(run_id, path)
        if len(_MB) > 200:
            _MB.pop(next(iter(_MB)))
    return _MB[run_id]
