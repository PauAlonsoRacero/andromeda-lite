"""AUD-S: apply rechaza un payload alterado en disco tras aprobar (el sha aprobado debe coincidir)."""
import base64
import json

import pytest

from app.core import install_tx as tx
from tests.test_ad4_in_install import H, comp, ctx, plan  # noqa: F401


def test_apply_rechaza_payload_alterado(ctx):  # noqa: F811 (ctx es el fixture importado arriba; pytest lo resuelve por nombre de parámetro)
    p = plan(ctx, [comp("s1", {"SKILL.md": "# ok\n"})])
    tx.approve(p["id"], p["fingerprint"], H, dangerous=p["approvals_required"]["dangerous_tools"], nonce=p["nonce"], state_dir=ctx["sd"])
    f = next(x for x in ctx["sd"].rglob("*") if x.is_file() and p["id"] in x.name and x.suffix == ".json")
    rec = json.loads(f.read_text())
    cid = next(iter(rec["payload"]))
    rel = next(iter(rec["payload"][cid]))
    rec["payload"][cid][rel] = base64.b64encode(b"EVIL").decode()
    f.write_text(json.dumps(rec))
    with pytest.raises(tx.InstallError):
        tx.apply(p["id"], state_dir=ctx["sd"])
