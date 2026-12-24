"""AUD S-07: la página del artefacto `page` solo se sirve en iframe cuando el navegador declara el destino."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import art_extra


@pytest.fixture()
def client(monkeypatch):
    app = FastAPI()
    app.include_router(art_extra.router)
    monkeypatch.setattr(art_extra, "_page_art", lambda aid: {"content": {"html": "<p>x</p>"}})
    monkeypatch.setattr(art_extra._pk, "build_document", lambda content, nonce, **_k: "<!doctype html><p>x</p>")
    return TestClient(app)


def test_documento_directo_rechazado(client):
    assert client.get("/api/art2/a1/page", headers={"Sec-Fetch-Dest": "document"}).status_code == 403


def test_iframe_y_sin_cabecera_se_sirven(client):
    assert client.get("/api/art2/a1/page", headers={"Sec-Fetch-Dest": "iframe"}).status_code == 200
    assert client.get("/api/art2/a1/page").status_code == 200
