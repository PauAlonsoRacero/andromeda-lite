#!/usr/bin/env python3
"""qa10_fixture_1_1.py — QA-10: construye una carpeta de datos «como la dejó la 1.1» EJECUTANDO código real, no escribiéndola a mano.

  scripts/qa10_fixture_1_1.py <carpeta_salida> [--forma actual|estricta] [--sin-node] [--refrescar-instantanea]

De dónde sale cada parte (ver docs/dev/qa10-robustez.md, «Qué es real y qué es sintético»):
  · ui_state.json (conversaciones + ajustes): el frontend REAL (`frontend/src/stores/chat.js` y `settings.js`, vía
    `scripts/qa10_fixture_1_1.mjs` con Node) genera las peticiones PUT /api/uistate/<clave> que hace el navegador; aquí se
    reproducen contra el router REAL `routes/uistate.py` SIN almacén de chats (la 1.1 no tenía `chats.db`: la ruta guardaba la
    clave en el JSON). Sin Node se reutiliza la instantánea `tests/fixtures/perfil_1_1/uistate_puts.json` (la misma salida,
    capturada una vez; `--refrescar-instantanea` la regenera).
  · memory.db: el esquema BASE de 1.1 (`memory.store._BASE_SCHEMA` + sus índices, `user_version=0`, vectores como JSON en
    `embedding`, `meta.embed_scheme = nomic-prefix-v1` como en 1.1.x). Las migraciones 1–3 las aplica el arranque real.
  · memory_profile.json: `memory.profile.MemoryProfile` real.
SINTÉTICO (no hay forma de saberlo sin un perfil 1.1 real): los textos, y que la 1.1 solo guardara EXACTAMENTE estas claves;
`--forma estricta` recorta las claves de conversación a las conocidas de 1.1 (hipótesis), `actual` deja las que escribe hoy el frontend.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SNAP = ROOT / "tests" / "fixtures" / "perfil_1_1" / "uistate_puts.json"
MJS = ROOT / "scripts" / "qa10_fixture_1_1.mjs"
CLAVES_CONV_1_1 = {"id", "title", "createdAt", "updatedAt", "projectId", "messages"}
CLAVES_MSG_1_1 = {"id", "role", "content", "timestamp", "metadata", "attachments", "branches", "rawResponses", "error", "streaming"}


def puts_del_frontend(*, usar_node: bool = True) -> tuple[list[dict], str]:
    """Devuelve (lista de {key,value}, origen). Origen: 'node' (frontend real ejecutado ahora) o 'instantanea'."""
    node = shutil.which("node") if usar_node else None
    if node and (ROOT / "frontend" / "node_modules" / "solid-js").exists():
        r = subprocess.run([node, "--conditions=browser", str(MJS)], cwd=ROOT, capture_output=True, text=True, timeout=120)  # nosec B603
        if r.returncode == 0 and r.stdout.strip():
            return json.loads(r.stdout), "node"
    return json.loads(SNAP.read_text(encoding="utf-8")), "instantanea"


def recortar_forma_1_1(puts: list[dict]) -> list[dict]:
    out = []
    for p in puts:
        v = p["value"]
        if p["key"] == "andromeda_conversations":
            v = [{**{k: c[k] for k in c if k in CLAVES_CONV_1_1},
                  "messages": [{k: m[k] for k in m if k in CLAVES_MSG_1_1} for m in c.get("messages", [])]} for c in v]
        out.append({"key": p["key"], "value": v})
    return out


def reproducir_uistate(data_dir: Path, puts: list[dict]) -> None:
    """Reproduce los PUT con el router REAL de uistate y sin `chat_store` (comportamiento de 1.1: todo va a ui_state.json)."""
    sys.path.insert(0, str(ROOT / "backend"))
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routes import uistate
    app = FastAPI()
    app.state.settings = type("S", (), {"memory_db_path": str(Path(data_dir) / "memory.db")})()
    app.include_router(uistate.router)
    with TestClient(app) as c:
        for p in puts:
            r = c.put("/api/uistate/" + p["key"], json={"value": p["value"]})
            assert r.status_code == 200, r.text


def crear_memoria_1_1(data_dir: Path, hechos: list[tuple[str, str, str, float]] | None = None, *, con_meta: bool = True, dim: int = 8) -> int:
    """memory.db con el esquema de 1.1 (sin PRAGMA user_version, vectores JSON). Usa las sentencias reales de memory.store."""
    sys.path.insert(0, str(ROOT / "backend"))
    from app.memory import embeddings as emb
    from app.memory import store as ms
    hechos = hechos or [("Prefiere respuestas breves", "preference", "chat", 0.8), ("Trabaja con Python y SQLite", "stack", "chat", 0.7),
                        ("Vive en Badalona", "profile", "chat", 0.6), ("Usa macOS en un portátil", "setup", "manual", 0.5)]
    db = Path(data_dir) / "memory.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)  # open_db-ok (esquema antiguo a propósito)
    try:
        con.execute(ms._BASE_SCHEMA)
        con.execute("CREATE INDEX IF NOT EXISTS idx_source ON memories(source)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_category ON memories(category)")
        if con_meta:
            con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
            con.execute("INSERT OR REPLACE INTO meta VALUES('embed_scheme', ?)", (emb.LEGACY_SCHEME_PREFIX,))
        for i, (txt, cat, src, imp) in enumerate(hechos):
            vec = [((i + 1) * (j + 1) % 7) / 7.0 for j in range(dim)]
            con.execute("INSERT INTO memories(id, content, embedding, source, category, importance, created_at, access_count) VALUES (?,?,?,?,?,?,?,?)",
                        (f"mem{i:03d}", txt, json.dumps(vec), src, cat, imp, f"2026-09-{10 + i:02d}T10:00:00Z", i))
        con.commit()
        return len(hechos)
    finally:
        con.close()


def crear_perfil_1_1(data_dir: Path) -> None:
    sys.path.insert(0, str(ROOT / "backend"))
    from app.memory.profile import MemoryProfile
    p = MemoryProfile(Path(data_dir) / "memory_profile.json")
    p.upsert_fact("nombre", "Se llama Ana")
    p.upsert_fact("lenguaje", "Programa en Python")
    p.set_manual("Prefiere explicaciones directas.")


def construir(destino: Path, *, forma: str = "actual", usar_node: bool = True) -> dict:
    """Crea la carpeta de datos 1.1 en `destino` y devuelve {puts_origen, n_conversaciones, n_mensajes, n_memorias}."""
    destino = Path(destino)
    destino.mkdir(parents=True, exist_ok=True)
    puts, origen = puts_del_frontend(usar_node=usar_node)
    if forma == "estricta":
        puts = recortar_forma_1_1(puts)
    reproducir_uistate(destino, puts)
    convs = next((p["value"] for p in puts if p["key"] == "andromeda_conversations"), [])
    n_mem = crear_memoria_1_1(destino)
    crear_perfil_1_1(destino)
    return {"puts_origen": origen, "n_conversaciones": len(convs), "n_mensajes": sum(len(c["messages"]) for c in convs), "n_memorias": n_mem,
            "forma": forma}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("salida", type=Path)
    ap.add_argument("--forma", choices=("actual", "estricta"), default="actual")
    ap.add_argument("--sin-node", action="store_true")
    ap.add_argument("--refrescar-instantanea", action="store_true", help="ejecuta el frontend real y reescribe tests/fixtures/perfil_1_1/uistate_puts.json")
    a = ap.parse_args(argv)
    if a.refrescar_instantanea:
        puts, origen = puts_del_frontend(usar_node=True)
        if origen != "node":
            print("no hay Node o frontend/node_modules: no se puede refrescar", file=sys.stderr)
            return 1
        SNAP.write_text(json.dumps(puts, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(construir(a.salida, forma=a.forma, usar_node=not a.sin_node), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
