"""Cuatro editores de Code en dos etapas. Solo SELECT acotados sobre SQLite en memoria."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import random
import re
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
SCHEMA = "products(id, price, initial, minimum), sales(pid, qty, status), deliveries(pid, qty, status)"
STAGES = [
    dict(
        sold="Devuelve pid, SUM(qty) AS units por pid de sales solo status='paid'.",
        received="Devuelve pid, SUM(qty) AS units por pid de deliveries solo status='received'.",
    ),
    dict(
        report="Devuelve id, revenue, balance para TODOS los productos. revenue=price por unidades vendidas. balance=initial más unidades recibidas menos vendidas.",
        reorder="Devuelve id, needed con WHERE balance < minimum. Excluye las filas sin déficit. needed=minimum menos balance. balance=initial más recibidas menos vendidas.",
    ),
]
STUB = "SELECT 0 AS pending"


def task(name, goal, stage):
    deps = " Usa ambas vistas existentes con LEFT JOIN directo por pid=id. Si falta una fila usa cero." if stage else ""
    schema = "products(id, price, initial, minimum)" if stage else SCHEMA
    return (
        f"Lee {name}.sql y usa edit_file para sustituir SELECT 0 AS pending por una consulta SQLite SELECT sin punto y coma. "
        f"{goal}{deps} Solo modifica {name}.sql. Esquema: {schema}."
    )


def extract(text, name):
    """Solo acepta el reemplazo completo del marcador conocido, sin aplicar parches a rutas externas."""
    header = f"--- a/{name}.sql\n+++ b/{name}.sql\n"
    if text.count(header) != 1:
        raise ValueError(f"{name}: falta una única propuesta")
    lines = text.split(header)[1].splitlines()
    if len(lines) < 3 or not re.fullmatch(r"@@ -1(?:,1)? \+1(?:,\d+)? @@", lines[0]) or lines[1] != "-" + STUB:
        raise ValueError(f"{name}: base inesperada")
    out = []
    for line in lines[2:]:
        if not line.startswith("+"):
            break
        out.append(line[1:])
    query = "\n".join(out).strip().removesuffix(";").strip()
    if len(query) > 2048 or not re.match(r"(?i)^SELECT\s", query) or ";" in query or "\x00" in query:
        raise ValueError(f"{name}: se requiere un SELECT breve")
    return query


def fixture(seed):
    rng = random.Random(seed)
    products = [(i, rng.randrange(1, 100), rng.randrange(12), rng.randrange(1, 10)) for i in range(10)]
    rows = []
    totals = []
    for good in ("paid", "received"):
        items = (
            [(rng.randrange(8), rng.randrange(1, 8), rng.choice([good, "cancelled"])) for _ in range(24)]
            if seed
            else []
        )
        rows.append(items)
        totals.append({i: sum(q for j, q, status in items if j == i and status == good) for i in range(10)})
    sold, received = totals
    expected = {
        key: sorted((i, n) for i, n in counts.items() if n) for key, counts in zip(STAGES[0], totals, strict=True)
    }
    expected.update(report=[], reorder=[])
    for i, price, initial, minimum in products:
        balance = initial + received[i] - sold[i]
        expected["report"].append((i, price * sold[i], balance))
        if balance < minimum:
            expected["reorder"].append((i, minimum - balance))
    return products, rows, expected


def validate(queries, seeds):
    def authorize(op, table, column, db, view):
        if op == sqlite3.SQLITE_READ:
            reads.add(table)
        if op == sqlite3.SQLITE_SELECT or (op == sqlite3.SQLITE_READ and table in tables):
            return sqlite3.SQLITE_OK
        if op == sqlite3.SQLITE_FUNCTION and column in ("sum", "coalesce", "ifnull"):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    tables = {"products", "sales", "deliveries", "sold", "received"}
    columns = dict(
        sold=["pid", "units"], received=["pid", "units"], report=["id", "revenue", "balance"], reorder=["id", "needed"]
    )
    checked = 0
    for seed in range(seeds):
        products, rows, expected = fixture(seed)
        con = sqlite3.connect(":memory:")
        try:
            con.execute("PRAGMA temp_store=MEMORY")
            con.execute("CREATE TABLE products(id,price,initial,minimum)")
            con.executemany("INSERT INTO products VALUES (?,?,?,?)", products)
            for name, items in zip(("sales", "deliveries"), rows, strict=True):
                con.execute(f"CREATE TABLE {name}(pid,qty,status)")
                con.executemany(f"INSERT INTO {name} VALUES (?,?,?)", items)
            for name in STAGES[0]:
                con.execute(f"CREATE VIEW {name} AS " + queries[name])
            con.execute("PRAGMA query_only=ON")
            con.set_authorizer(authorize)
            for name, query in queries.items():
                reads = set()
                ticks = iter(range(300))
                con.set_progress_handler(lambda: next(ticks, None) is None, 1000)
                cur = con.execute(query)
                if name in STAGES[1] and not set(STAGES[0]) <= reads:
                    raise ValueError(f"{name}: faltan vistas de la primera etapa")
                if [d[0].lower() for d in cur.description] != columns[name] or sorted(cur.fetchmany(11)) != expected[
                    name
                ]:
                    raise ValueError(f"{name}: resultado incorrecto con semilla {seed}")
                checked += 1
        finally:
            con.close()
    return checked


async def run(root, args):
    from app.agent.loop import AgentLoop
    from app.agent.registry import build_registry
    from app.agent.subagents import load
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    from app.inference.backend import OllamaBackend
    from app.agent.permissions import PermissionEngine

    profiles = {"editor": load()["editor"]}
    reg = build_registry(subagents=profiles, patch=True, web=False, cli=False, memory=False)
    ctx = ToolContext(Workspace(root), extra={"subagent_profiles": profiles})
    backend = OllamaBackend(
        "http://127.0.0.1:11434",
        "gemma4:12b",
        options=dict(num_ctx=16384, num_predict=384, temperature=0, seed=19),
        think_level="low",
    )
    metrics = dict(calls=0, input=0, output=0, approvals=0)

    async def chat(messages, opts):
        reply = await backend.chat(messages, opts)
        metrics["calls"] += 1
        metrics["input"] += reply.usage.get("prompt_eval_count", 0)
        metrics["output"] += reply.usage.get("eval_count", 0)
        return reply

    async def approve(req):
        metrics["approvals"] += 1
        return req.tool == "subagent_run" and req.args == job

    agent = AgentLoop(
        reg,
        chat,
        ctx,
        only_tools={"read_file", "edit_file", "apply_patch", "subagent_run"},
        engine=PermissionEngine(reg, ctx.workspace, mode="ask"),
        approver=approve,
        max_seconds=240,
    )
    start = agent._t0 = time.monotonic()
    for stage in STAGES:
        for name in stage:
            (root / f"{name}.sql").write_text(STUB + "\n")
    queries = {}
    for i, stage in enumerate(STAGES):
        a, b = [task(name, goal, i) for name, goal in stage.items()]
        job = dict(name="editor", task=a, parallel_task=b)
        if i:
            job["context"] = ", ".join(f"{key}(pid, units)" for key in queries)
        before = {p.name: p.read_bytes() for p in root.iterdir()}
        result = await agent._run_call(dict(name="subagent_run", arguments=dict(job)))
        done = [e for e in agent.events if e["type"] == "subagent_done"]
        error = ""
        try:
            if before != {p.name: p.read_bytes() for p in root.iterdir()}:
                raise ValueError("cambio inesperado en el proyecto")
            if (
                len(done) != 2 * (i + 1)
                or len({e.get("child_id") for e in done}) != len(done)
                or not all(e["ok"] and e.get("changes") == 1 for e in done)
            ):
                raise ValueError("editores incompletos")
            queries.update({name: extract(result, name) for name in stage})
            checks = validate(queries, args.seeds)
        except (ValueError, TypeError, sqlite3.Error) as exc:
            error = str(exc)[:150]
            checks = 0
        print(
            json.dumps(
                dict(
                    stage=i + 1,
                    seconds=round(time.monotonic() - start, 3),
                    editors=len(done),
                    checks=checks,
                    error=error,
                    ok=not error,
                    **metrics,
                    **({"queries": queries, "preview": result[:1200]} if args.verbose else {}),
                )
            ),
            flush=True,
        )
        if error:
            return 1
        if not i:
            for name, sql in queries.items():
                (root / f"{name}.sql").write_text(sql + "\n")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=100)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.seeds <= 1000:
        parser.error("seeds debe estar entre 1 y 1000")
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(
            HOME=tmp, ANDROMEDA_ENVIRONMENT="test", ANDROMEDA_DATA_DIR=tmp + "/data", ANDROMEDA_SECRETS_BACKEND="file"
        )
        root = Path(tmp).resolve() / "ws"
        root.mkdir()
        raise SystemExit(asyncio.run(run(root, args)))
