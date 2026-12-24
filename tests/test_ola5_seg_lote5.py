"""Ola 5 / lote 5: correcciones de las auditorías 3-dic (seguridad y calidad del backend)."""
import asyncio
import base64
import hashlib
import json

import pytest

from app.agent import sandbox
from app.agent.loop_support import CancelFlag, cancellable
from app.agent.effect_journal import REPLAY_SUFFIX, ToolEffectJournal
from app.agent.mas_tasks import TaskRepository
from app.core import update_verify as uv
from app.mcp import elicitation


# ── sandbox auto: aislamientos parciales ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("kind", ["unshare", "jobobject"])
def test_auto_rechaza_aislamiento_parcial(monkeypatch, kind):
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "auto")
    monkeypatch.delenv("ANDROMEDA_SANDBOX_ALLOW_PARTIAL", raising=False)
    info = sandbox.SandboxInfo(kind, True, "unrestricted", kind == "unshare", "unrestricted", "parcial")
    assert sandbox.blocked_by_policy(info)
    monkeypatch.setenv("ANDROMEDA_SANDBOX_ALLOW_PARTIAL", "1")
    assert sandbox.blocked_by_policy(info) is None


def test_auto_acepta_bwrap(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "auto")
    assert sandbox.blocked_by_policy(sandbox.SandboxInfo("bwrap", True, "project", True, "minimal", "ok")) is None


# ── /metrics con token ───────────────────────────────────────────────────────────────────────────
def test_metrics_exige_token(monkeypatch):
    from fastapi.testclient import TestClient
    from app import create_app
    app = create_app()
    monkeypatch.delenv("ANDROMEDA_METRICS_PUBLIC", raising=False)
    c = TestClient(app, headers={"X-Andromeda-Token": ""})        # el conftest añade el token por defecto: aquí sin él
    assert c.get("/metrics").status_code == 403
    assert c.get("/metrics", headers={"Authorization": "Bearer mal"}).status_code == 403
    assert c.get("/metrics", headers={"Authorization": f"Bearer {app.state.session_token}"}).status_code == 200
    assert c.get("/metrics", headers={"X-Andromeda-Token": app.state.session_token}).status_code == 200
    monkeypatch.setenv("ANDROMEDA_METRICS_PUBLIC", "1")
    assert c.get("/metrics").status_code == 200


# ── elicitación: más idiomas ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("t", ["Mot de passe", "Passwort", "Kennwort", "密码", "Security code", "SSN", "pwd", "Clé API", "Cle API",
                               "Contrasenya", "API-Schlüssel", "验证码", "Jeton d'accès"])
def test_elicitacion_detecta_secretos_multiidioma(t):
    assert elicitation.looks_secret(t)


@pytest.mark.parametrize("t", ["Nombre", "Ciudad", "Vorname", "Adresse e-mail", "城市", "Color favorito", "Straße"])
def test_elicitacion_sin_falsos_positivos(t):
    assert not elicitation.looks_secret(t)


# ── actualizaciones: ligadura de tag y anti-rollback (claves efímeras) ───────────────────────────
def _firmado(tag):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    k = Ed25519PrivateKey.generate()
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    st = json.dumps({"tag": tag}).encode()
    sums = f"{hashlib.sha256(st).hexdigest()}  release-status.json\n".encode()
    return pub, sums, base64.b64encode(k.sign(sums)).decode(), st


def test_firma_valida_y_ligada():
    pub, sums, sig, st = _firmado("v1.3.0")
    assert uv.verify_sums(sums, sig, [pub]) == "verified"
    assert uv.bind_release(sums.decode(), st, "v1.3.0", "1.2.0") == "ok"
    assert uv.bind_release(sums.decode(), st, "v1.4.0", "1.2.0") == "tag_mismatch"
    assert uv.bind_release(sums.decode(), st, "v1.3.0", "1.5.0") == "rollback"
    assert uv.bind_release(sums.decode(), None, "v1.3.0", "1.2.0") == "unbound"
    assert uv.bind_release(sums.decode(), b'{"tag":"v9"}', "v1.3.0", "1.2.0") == "unbound"   # no cubierto por las sumas


def test_sin_clave_es_no_key():
    assert uv.verify_sums(b"x", "AAAA", []) == "no_key"


def test_gen_update_key(tmp_path):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("gen_update_key", Path(__file__).resolve().parent.parent / "scripts" / "gen_update_key.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    out = tmp_path / "k.key"
    assert m.main(["--out", str(out)]) == 0 and (out.stat().st_mode & 0o777) == 0o600
    assert m.main(["--out", str(out)]) == 2                                   # no sobrescribe
    assert m.main(["--out", str(m.RAIZ / "k.key")]) == 2                      # nunca dentro del repo
    priv, pub = m.generate()
    assert len(base64.b64decode(pub)) == 32 and len(base64.b64decode(priv)) == 32


# ── ledger ───────────────────────────────────────────────────────────────────────────────────────
def test_orfana_de_begin_no_bloquea(tmp_path):
    repo = TaskRepository(tmp_path / "e.db", max_active=1000)
    repo.add_task("run-1:zz:1", "run-1", step_id="x#0", input_digest="d")           # huérfana pendiente de un begin muerto
    j = ToolEffectJournal(repo, "run-1")
    act, h = j.begin("envia", {"x": 1})
    assert act == "execute"
    j.confirm(h, "ok")
    act2, _ = j.begin("envia", {"x": 2})
    assert act2 == "execute"


def test_skip_persiste_repeticion_consumida(tmp_path):
    repo = TaskRepository(tmp_path / "e.db", max_active=1000)
    j1 = ToolEffectJournal(repo, "run-1")
    a, h = j1.begin("envia", {"x": 1})
    j1.confirm(h, "ok")
    notas = []
    j2 = ToolEffectJournal(repo, "run-1")                                           # reanudación: _occ vuelve a 0
    j2.on_replay = lambda n, args: notas.append({"tool": n + REPLAY_SUFFIX, "fp": hashlib.sha256(b"").hexdigest()[:12]})
    assert j2.begin("envia", {"x": 1})[0] == "skip" and len(notas) == 1
    from app.agent.mas_tasks import input_digest
    seed = [{"tool": "envia" + REPLAY_SUFFIX, "fp": input_digest({"x": 1})[:12]}]
    j3 = ToolEffectJournal(repo, "run-1", seed_replays=seed)                        # otro reinicio: la repetición ya se consumió
    assert j3.begin("envia", {"x": 1})[0] == "execute"


# ── CancelFlag sin fuga ──────────────────────────────────────────────────────────────────────────
def test_cancelflag_no_acumula_waiters():
    async def main():
        f = CancelFlag()
        for _ in range(20):
            assert await cancellable(asyncio.sleep(0, result=1), f) == 1
        await asyncio.sleep(0)
        assert f._waiters == []
        t = asyncio.ensure_future(f.wait())
        await asyncio.sleep(0)
        t.cancel()
        await asyncio.sleep(0)
        assert f._waiters == []
    asyncio.run(main())


# ── aprobaciones idénticas en paralelo ───────────────────────────────────────────────────────────
def test_aprobaciones_identicas_en_paralelo_se_serializan():
    from app.agent.jobs import Job

    class Req:
        id, tool, args, preview, reason, fingerprint = "fp1", "t", {}, "", "", "fp1"
        extra: dict = {}

    async def main():
        j = Job("J")
        r1, r2 = Req(), Req()
        r1.extra, r2.extra = {}, {}
        t1, t2 = asyncio.ensure_future(j.approver(r1)), asyncio.ensure_future(j.approver(r2))
        await asyncio.sleep(0.01)
        first = j.pending["fp1"]
        first.set_result(True)
        await asyncio.sleep(0.01)
        assert t1.result() is True and not t2.done()
        j.pending["fp1"].set_result(False)
        assert await t2 is False and j.pending == {}
    asyncio.run(main())
