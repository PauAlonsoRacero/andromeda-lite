"""SEC-05 (Plan Maestro v10, G-017/G-028): los límites de tamaño se aplican a los bytes REALMENTE recibidos, por ruta."""
import asyncio
import json

import pytest

MB = 1024 * 1024


async def _trozos(total_mb: int, prefijo: bytes = b'{"value":"', sufijo: bytes = b'"}'):
    yield prefijo
    for _ in range(total_mb):
        yield b"a" * MB
    yield sufijo


@pytest.mark.asyncio
async def test_cuerpo_chunked_grande_da_413_y_no_se_guarda(app_client):
    r = await app_client.put("/api/uistate/zz_sec05", content=_trozos(17), headers={"Content-Type": "application/json"})
    assert r.status_code == 413, r.text[:200]
    assert r.json()["error_key"] == "err.body_too_large"
    g = await app_client.get("/api/uistate/zz_sec05")
    assert g.json()["value"] is None


@pytest.mark.asyncio
async def test_json_de_20_mb_con_content_length_da_413(app_client):
    cuerpo = b'{"value":"' + b"a" * (20 * MB) + b'"}'
    r = await app_client.put("/api/uistate/zz_sec05b", content=cuerpo, headers={"Content-Type": "application/json"})
    assert r.status_code == 413


@pytest.mark.asyncio
async def test_un_cuerpo_chunked_pequeno_sigue_funcionando(app_client):
    r = await app_client.put("/api/uistate/zz_sec05c", content=_trozos(1), headers={"Content-Type": "application/json"})
    assert r.status_code == 200, r.text[:200]


def test_tabla_de_limites_unica_y_coherente_con_las_rutas():
    from app.core import body_limits as bl
    from app.routes import backup as rb
    from app.media import voice
    assert bl.limit_for("/api/uistate/x") == bl.DEFAULT_LIMIT == 15 * MB
    assert bl.limit_for("/api/backup/inspect") >= rb.MAX_UPLOAD == bl.BACKUP_UPLOAD      # G-028: ya no se contradicen
    assert bl.limit_for("/api/voice/transcribe") >= voice.MAX_BYTES
    assert bl.limit_for("/api/backup/restore") == bl.DEFAULT_LIMIT                       # el resto de la copia es JSON pequeño
    from app import middleware_security as ms
    assert ms.MAX_BODY_BYTES == bl.DEFAULT_LIMIT


@pytest.mark.asyncio
async def test_la_ruta_de_copias_acepta_un_archivo_mayor_que_el_limite_general(app_client):
    archivo = b"PK" + b"\0" * (16 * MB)                       # no es un zip válido: debe llegar a la ruta y fallar ALLÍ (422), no por tamaño
    r = await app_client.post("/api/backup/inspect", files={"file": ("copia.zip", archivo, "application/zip")})
    assert r.status_code == 422, r.status_code


def test_la_subida_se_escribe_a_disco_por_trozos_con_tope(tmp_path):
    from types import SimpleNamespace
    from app.core import backup as bk

    class _Subida:
        def __init__(self, total):
            self.q = total

        async def read(self, n):
            dar = min(n, self.q)
            self.q -= dar
            return b"z" * dar

    app = SimpleNamespace(state=SimpleNamespace(settings=SimpleNamespace(memory_db_path=str(tmp_path / "memory.db"))))
    ruta = asyncio.run(bk.copy_stream_into_backups(app, _Subida(3 * MB), limite=4 * MB))
    assert ruta.stat().st_size == 3 * MB and ruta.name.startswith("andromeda-importada-")
    with pytest.raises(bk.BackupError):
        asyncio.run(bk.copy_stream_into_backups(app, _Subida(5 * MB), limite=4 * MB))
    assert [p.name for p in ruta.parent.iterdir() if p.suffix != ".zip"] == []            # sin parciales


def test_middleware_puro_corta_sin_content_length():
    """Unidad: el envoltorio de `receive` cuenta bytes y responde 413 aunque la app trague excepciones."""
    from app.core.body_limits import BodyLimitMiddleware
    enviados, leido = [], []

    async def app(scope, receive, send):
        while True:
            m = await receive()
            if m["type"] != "http.request":
                break
            leido.append(len(m.get("body", b"")))
            if not m.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    cola = [{"type": "http.request", "body": b"x" * 600, "more_body": True}, {"type": "http.request", "body": b"x" * 600, "more_body": False}]

    async def receive():
        return cola.pop(0)

    async def send(m):
        enviados.append(m)

    mw = BodyLimitMiddleware(app, limit_for=lambda path: 1000)
    asyncio.run(mw({"type": "http", "method": "POST", "path": "/api/x", "headers": []}, receive, send))
    assert [m["status"] for m in enviados if m["type"] == "http.response.start"] == [413]
    assert json.loads(enviados[-1]["body"])["error_key"] == "err.body_too_large"


# ── SEC-05, segunda parte: skills .zip y adjuntos del chat con límites propios ────────────────────────────────────────
def test_la_ruta_de_skills_tiene_un_limite_coherente_con_el_zip_permitido():
    from app.core import body_limits as bl
    from app.skills import spec
    # Un .zip de ZIP_MAX_TOTAL bytes en base64 (×4/3) dentro de un JSON debe CABER; antes chocaba con el general de 15 MB.
    necesario = spec.ZIP_MAX_TOTAL * 4 // 3 + 64 * 1024
    for ruta in ("/api/skills/import", "/api/skills/validate"):
        assert bl.limit_for(ruta) >= necesario > bl.DEFAULT_LIMIT, ruta


@pytest.mark.asyncio
async def test_un_zip_de_skill_mayor_que_el_tope_da_413_antes_de_abrirlo(app_client, monkeypatch):
    import base64
    from app.skills import spec
    monkeypatch.setattr(spec, "ZIP_MAX_TOTAL", 1024)
    abierto = []
    import zipfile
    real = zipfile.ZipFile
    monkeypatch.setattr(zipfile, "ZipFile", lambda *a, **k: abierto.append(1) or real(*a, **k))
    r = await app_client.post("/api/skills/validate", json={"zip_base64": base64.b64encode(b"PK" + b"\0" * 4096).decode()})
    assert r.status_code == 413 and r.json()["error_key"] == "err.body_too_large" and abierto == []


def test_el_chat_acepta_un_numero_acotado_de_imagenes():
    from pydantic import ValidationError
    from app.models.schemas import ChatRequest
    ChatRequest(prompt="hola", images=["iVBOR"] * 10)
    with pytest.raises(ValidationError):
        ChatRequest(prompt="hola", images=["iVBOR"] * 11)
