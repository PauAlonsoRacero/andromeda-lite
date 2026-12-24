"""Carga local con datos sintéticos, páginas controladas y MCP por stdio."""

import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        body = (
            "<html><title>Marte</title><article>" + "Marte es el planeta rojo. " * 80 + "</article></html>"
        ).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def run(root, seconds):
    import psutil
    from app.memory.profile import MemoryProfile
    from app.agent.web import make_fetch_tool, make_search_tool
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    from app.skills.loader import SkillRegistry
    from app.skills.router import route
    from app.agent.plan import PlanStore

    p = MemoryProfile(root / "profile.json")
    plan = PlanStore(root / "plan")
    for n in range(500):
        f = root / "skills" / f"tema-{n}" / "SKILL.md"
        f.parent.mkdir(parents=True)
        f.write_text(
            f"---\nname: tema-{n}\ndescription: Analiza informes de astronomia planeta{n}\n---\nLee los datos del sistema solar.",
            encoding="utf-8",
        )
    skills = SkillRegistry(root / "skills")
    assert len(skills.skills) == 500, len(skills.skills)
    ctx = ToolContext(Workspace(root=root))
    http = build_opener(ProxyHandler({}))
    server = ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    async def fetch(url):
        with http.open("http://127.0.0.1:%s/" % server.server_port, timeout=4) as resp:
            return dict(body=resp.read(), content_type="text/html", encoding="utf-8", url=url)

    async def search(q, k):
        return [dict(url="https://example.org/", title="Marte", snippet="Marte es rojo")]

    get = make_fetch_tool(fetch)
    find = make_search_tool(search)
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "cli/andromeda_cli.py"), "studio", "mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        cwd=root,
    )
    start = time.monotonic()
    counter = 0
    me = psutil.Process()
    other = psutil.Process(proc.pid)
    from collections import Counter, defaultdict, deque

    measures = defaultdict(lambda: deque(maxlen=4096))
    counts = Counter()

    def timed(key, fn, *args):
        t = time.perf_counter()
        v = fn(*args)
        counts[key] += 1
        measures[key].append((time.perf_counter() - t) * 1000)
        return v

    def rpc(name, args):
        msg = dict(jsonrpc="2.0", method="tools/call", id=counter, params=dict(name=name, arguments=args))
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
        result = json.loads(proc.stdout.readline())["result"]
        assert not result["isError"] and json.loads(result["content"][0]["text"])["total"]

    def report():
        from app.observability import diagnostics

        diag = diagnostics.stats()
        saved = p.get()
        assert not saved["facts"]
        print(
            json.dumps(
                dict(
                    seconds=round(time.monotonic() - start, 2),
                    iterations=counter,
                    rss_mb=round(me.memory_info().rss / 1e6, 2),
                    mcp_mb=round(other.memory_info().rss / 1e6, 2),
                    diag_events=diag["total"],
                    diag_bytes=diag["approx_bytes"],
                    fds=me.num_fds(),
                    stale_origin=len(saved["origin"]),
                    stats={
                        k: dict(
                            n=counts[k],
                            window=len(v),
                            p50_ms=round(statistics.median(v), 3),
                            p95_ms=round(sorted(v)[int(0.95 * (len(v) - 1))], 3),
                        )
                        for k, v in measures.items()
                    },
                )
            ),
            flush=True,
        )

    try:
        until = 0
        while time.monotonic() - start < seconds or not counter:
            counter += 1
            base = counter * 8
            for i in range(base, base + 8):
                timed("insert", p.upsert_fact, f"color{i}", f"Prefiere el tono azul {i}", "ai")
            for i in range(base, base + 8):
                timed("overwrite", p.upsert_fact, f"color{i}", f"Prefiere el tono rojo {i}", "ai")
            assert all("rojo" in v for v in p.get()["facts"].values()) and len(p.get()["facts"]) == 8
            for i in range(base, base + 8):
                assert timed("delete", p.delete_fact, f"color{i}")
            for j in range(12):
                items = [dict(text=f"Analizar informe {i}", status="done" if i <= j else "pending") for i in range(12)]
                timed("plan", plan.set, "demo", items)
                assert len(plan.get("demo")) == 12
                d = timed("skills", route, skills, f"/tema-{(counter + j) % 500} analizar datos")
                assert d.selected
            timed("automatic_skills", route, skills, f"Analiza informes de astronomia planeta{counter % 500}")
            for j in range(5):
                assert "Marte" in timed("fetch", get.handler, ctx, dict(url="https://example.org/"))
                assert "Marte" in timed("search", find.handler, ctx, dict(query="Marte"))
            timed("routes", rpc, "andromeda_routes", dict(query="code"))
            timed("symbols", rpc, "andromeda_symbols", dict(query="AgentLoop"))
            if time.monotonic() - start >= until:
                report()
                until += 15
            time.sleep(0.04)
        report()
    finally:
        proc.stdin.close()
        proc.wait(timeout=8)
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=300)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(
            ANDROMEDA_ENVIRONMENT="test",
            ANDROMEDA_DATA_DIR=tmp,
            ANDROMEDA_WORKSPACE=tmp,
            ANDROMEDA_SECRETS_BACKEND="file",
        )
        run(Path(tmp), args.seconds)
