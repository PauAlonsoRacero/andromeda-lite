"""Carga de indexación y consulta con documentos y skills sintéticas."""

from pathlib import Path
import tempfile
import statistics
import json
import sys
import time
import os

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


def measure(fn, n):
    times = []
    for i in range(n):
        start = time.perf_counter()
        fn(i)
        times.append((time.perf_counter() - start) * 1000)
    return dict(first=times[0], median=statistics.median(times[1:]), p95=sorted(times)[int(n * 0.95) - 1])


def main(root):
    os.environ.update(HOME=str(root), ANDROMEDA_DATA_DIR=str(root / "data"))
    from app.rag.bm25 import BM25Index
    from app.skills.loader import SkillRegistry
    from app.skills.router import route
    from app.agent.permission_matrix import registro_completo
    from app.agent.loop import AgentLoop
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace

    idx = BM25Index(root / "demo", persist=False, prune=False)
    start = time.perf_counter()
    for i in range(3000):
        idx.add_document(str(i), f"tema{i} datos datos informe grupo{i % 25} astronomia")
    build = (time.perf_counter() - start) * 1000

    def search(i):
        assert idx.query(f"tema{i} grupo{i % 25}")[0]["doc_id"] == str(i)

    for i in range(500):
        p = root / "skills" / f"tema-{i}" / "SKILL.md"
        p.parent.mkdir(parents=True)
        p.write_text(
            f"---\nname: tema-{i}\ndescription: Analiza informes de astronomia planeta{i}\n---\nLee los datos del sistema solar.",
            encoding="utf-8",
        )
    skills = SkillRegistry(root / "skills")
    assert len(skills.skills) == 500
    agent = AgentLoop(registro_completo(), None, ToolContext(Workspace(root)))
    from app.agent.web import passages

    page = "Datos de la Tierra y de sus satélites. " * 4000 + "Código centauro482."

    def web(i):
        assert "centauro482" in passages(page, "centauro482")

    import asyncio
    from app.context.meter import ContextMeter

    ctx_agent = AgentLoop(
        registro_completo(), None, ToolContext(Workspace(root)), num_ctx=131072, meter=ContextMeter(root / "meter.db")
    )
    msgs = [dict(role="user", content="mensaje largo de prueba " * 100) for _ in range(50)]
    schemas = ctx_agent._schemas()
    with asyncio.Runner() as runner:
        context = measure(lambda i: runner.run(ctx_agent._precompactar(msgs, schemas)), 50)
    from app.agent.tool_prune import nombradas

    prompt = "Revisa el fichero de trabajo y sus referencias. " * 120 + "Usa read_file y list_dir."

    def named(i):
        assert {"read_file", "list_dir"} <= nombradas(schemas, prompt)

    print(
        json.dumps(
            dict(
                named=measure(named, 100),
                web=measure(web, 50),
                context=context,
                build_ms=build,
                search=measure(search, 300),
                common=measure(lambda i: idx.query("datos informe"), 100),
                skills=measure(lambda i: route(skills, f"Analiza informes de astronomia planeta{i}"), 300),
                schemas=measure(lambda i: agent._schemas(), 500),
            )
        )
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(tmp))
