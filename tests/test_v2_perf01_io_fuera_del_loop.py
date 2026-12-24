"""V2-PERF-01: las rutas de archivos no bloquean el bucle de eventos; el trabajo mutante termina aunque el cliente cancele."""
import asyncio
import time

import httpx
from fastapi import FastAPI

from app.core.workspace import Workspace
from app.routes import files as rf


def _app():
    a = FastAPI()
    a.include_router(rf.router, prefix="/api/files")
    return a


async def _ticks_durante(coro_factory):
    ticks = 0
    stop = False

    async def ticker():
        nonlocal ticks
        while not stop:
            await asyncio.sleep(0.01)
            ticks += 1
    t = asyncio.create_task(ticker())
    t0 = time.perf_counter()
    r = await coro_factory()
    dur = time.perf_counter() - t0
    stop = True
    await t
    return r, ticks, dur


def test_copy_lento_no_congela_el_loop(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")

    def lento(self, *a, **k):
        time.sleep(0.4)
        return self.write("b.txt", "x")
    monkeypatch.setattr(Workspace, "copy", lento)

    async def main():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_app()), base_url="http://t") as c:
            return await _ticks_durante(lambda: c.post("/api/files/copy", json={"src": "a.txt", "dst": "b.txt"}))
    r, ticks, dur = asyncio.run(main())
    assert r.status_code == 200 and dur >= 0.4
    assert ticks >= 15, f"el bucle se bloqueó: {ticks} ticks en {dur:.2f}s"


def test_cancelar_la_peticion_no_deja_la_operacion_a_medias(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    hecho = []

    def lento(self, *a, **k):
        time.sleep(0.3)
        hecho.append(1)
        return self.write("c.txt", "x")
    monkeypatch.setattr(Workspace, "move", lento)

    async def main():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_app()), base_url="http://t") as c:
            t = asyncio.create_task(c.post("/api/files/move", json={"src": "a", "dst": "c.txt"}))
            await asyncio.sleep(0.05)
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
            await asyncio.sleep(0.5)
    asyncio.run(main())
    assert hecho == [1] and (tmp_path / "c.txt").exists()      # la operación terminó entera, no se abandonó a medias


def test_pool_acotado():
    assert rf._IO_POOL._workers <= 8
