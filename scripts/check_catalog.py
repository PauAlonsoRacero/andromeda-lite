"""Contrasta llamadas de Ollama con fixtures cerrados. Solo ejecuta argumentos definidos aquí."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
from ollama_catalog import CASES


def check(tmp, records, vision):
    from app.agent.permission_matrix import registro_completo
    from app.agent.coerce import coerce_args
    from app.agent.tools import ToolContext
    from app.agent.plan import PlanStore
    from app.agent.web import make_search_tool, make_fetch_tool
    from app.core.workspace import Workspace
    from app.core.projects import save_file
    from app.artifacts.tools import store
    from app.memory.profile import MemoryProfile
    from app.code.threads import ThreadStore
    from app.chats.store import ChatStore, CHAT_MIGRATIONS
    from app.migrations.runner import run_migrations
    from PIL import Image

    root = (tmp / "ws").resolve()
    root.mkdir()
    reg = registro_completo()
    assert set(reg.names()) == set(CASES) == set(records)
    db = tmp / "chat.db"
    assert run_migrations(db, CHAT_MIGRATIONS, backup_root=tmp / "backups").ok
    chats = ChatStore(db)
    chats.upsert_conversation(
        dict(id="c1", title="Marte", messages=[dict(id="m1", role="user", content="El planeta Marte es rojo")])
    )
    profile = MemoryProfile(tmp / "demo.json")
    profile.upsert_fact("color", "Color azul")
    profile.upsert_fact("tono", "Prefiere turquesa")
    threads = ThreadStore(tmp / "threads.db")
    thread = threads.create("f1", "Prueba", parent="demo")
    project = "demo21"
    save_file(project, "planetas.txt", b"Marte es el planeta rojo. La Tierra es azul.")
    ws = Workspace(root=root)
    ctx = ToolContext(
        ws,
        chat_store=chats,
        extra=dict(
            data_dir=tmp / "data",
            conv_id="demo",
            folder_id="f1",
            thread_store=threads,
            thread_kick=lambda: None,
            thread_model="gemma4:12b",
            memory_profile=profile,
            result_archive={"demo01": "Resultado Marte"},
            plan_store=PlanStore(tmp / "plans"),
            vision=dict(model="gemma4:12b", base="http://127.0.0.1:11434") if vision else {},
        ),
    )
    Image.new("RGB", (128, 128), "red").save(root / "muestra.png")
    sheets = store()
    art = sheets.create("docs", "Prueba", template="blank")

    async def fetch(url):
        return dict(body=b"Marte es rojo.", content_type="text/plain", encoding="utf-8", url=url)

    async def search(q, k):
        return [dict(url="https://example.org/", title="Marte", snippet="Marte es rojo")]

    order = "read_document search_docs memory_write thread_tell".split()
    order += sorted(set(CASES) - set(order) - {"memory_forget", "move", "thread_status"})
    order += ["memory_forget", "move", "thread_status"]
    failures = 0
    for name in order:
        exp = CASES[name]
        r = records[name]
        match = False
        if r.get("called") == name and isinstance(r.get("args"), dict):
            got = coerce_args(name, reg.get(name).parameters, r["args"], root=root).args
            match = got == exp or name == "thread_list" and got == {"include_resolved": False}
        args = dict(exp)
        for k, v in {
            "base.txt": "azul\n",
            "borrar.txt": "Marte",
            "datos.csv": "n\n17\n25\n",
            "suma.py": "def sumar(a,b):\n    return a+b\n",
            "planetas.txt": "Marte es el planeta rojo.",
        }.items():
            (root / k).write_text(v, encoding="utf-8")
        ctx.extra.pop("project_id", None)
        ctx.extra.pop("thread_id", None)
        if name in ("search_docs", "read_doc_chunk", "memory_create", "memory_view", "memory_replace"):
            ctx.extra["project_id"] = project
        if name.startswith("thread_") and name not in ("thread_inbox", "thread_list", "thread_read", "thread_spawn"):
            ctx.extra["thread_id"] = thread["id"]
        if args.get("id") == "abc123456789":
            args["id"] = art["id"]
        if name == "read_doc_chunk":
            args["id"] = (ctx.extra.get("rag_ids_seen") or ["missing"])[0]
        if name == "thread_read":
            args["thread_id"] = thread["id"]
        mode = "local"
        t = time.perf_counter()
        try:
            if name == "command_stop":
                from app.agent import background

                proc = background.start(["/bin/sleep", "15"], root, command="sleep 15", session=str(root))
                args["id"] = proc.id
            if name == "edit_memory":
                from app.memory import blocks as mb
                from app.memory.store import SemanticMemoryStore

                mem = SemanticMemoryStore(db_path=str(tmp / "mem.db"), ollama_url="http://127.0.0.1:1")

                async def sin_vec(texts, kind="document"):
                    return [None for _ in texts]

                mem.embed.embed_batch = sin_vec
                bid = asyncio.run(mem.add_fact("Prefiere azul", origin="ai", confidence=0.5, decide=False))
                mb.update_block(mem, bid, label="color", by="model")
                ctx.extra["memory_store"] = mem
            if name in ("fetch_url", "web_search"):
                mode = "fixture"
                tool = make_fetch_tool(fetch) if name == "fetch_url" else make_search_tool(search)
                out = tool.handler(ctx, args)
            else:
                if name == "thread_spawn":
                    mode = "queue_only"
                out = reg.call(name, args, ctx)
            text = str(out)
            assert text and not text.lower().startswith(("error:", "error ")), text[:110]
            if name in ("apply_patch", "edit_file"):
                assert (root / "base.txt").read_text().strip() == "verde", text[:120]
            if name == "artifact_patch":
                assert sheets.get(art["id"])["content"]["blocks"][0]["text"] == "Marte"
            if name in ("write_file", "create_presentation", "create_document", "artifact_export"):
                assert (root / ("outputs" if name == "create_document" else ".") / args["path"]).stat().st_size > 0, (
                    text[:110]
                )
            if name in ("copy", "move"):
                assert (root / args["dst"]).read_text() == "azul\n"
            if name == "delete":
                assert not (root / "borrar.txt").exists()
            if name in (
                "search_docs",
                "read_doc_chunk",
                "search_chats",
                "leer_documento",
                "buscar_en_documentos",
                "grep_en_documentos",
                "fetch_url",
                "web_search",
                "read_tool_result",
            ):
                assert "marte" in text.lower(), text[:110]
            if name == "read_document":
                assert "planetas.txt" in text and "25" in text, text[:110]
            if name == "edit_memory":
                assert "verde" in str(mb.list_blocks(mem)), text[:110]
            if name == "query_data" or name == "run_analysis":
                assert "42" in text, text[:100]
            if name == "read_image":
                assert "roj" in text.lower() or "red" in text.lower(), text[:100]
            if name == "update_plan":
                assert ctx.extra["plan_store"].get("demo")
            if name == "memory_forget":
                assert "turquesa" not in profile.get()["text"].lower()
            if name == "memory_edit":
                assert "verde" in profile.get()["text"].lower()
            result = dict(ok=True, preview=text[:95].replace(str(tmp), "<tmp>"))
        except Exception as exc:
            result = dict(ok=False, reason=(type(exc).__name__ + ": " + str(exc))[:180].replace(str(tmp), "<tmp>"))
        finally:
            if name == "edit_memory" and ctx.extra.get("memory_store"):
                ctx.extra.pop("memory_store").close()
        guard = {"generate_image": "no está configurada", "subagent_run": "solo funciona dentro del bucle"}
        if name in guard and guard[name] in result.get("reason", ""):
            mode = "guard"
        failures += int(not match or (not result["ok"] and mode != "guard"))
        print(
            json.dumps(
                dict(tool=name, normalized=match, mode=mode, ms=round((time.perf_counter() - t) * 1000, 2), **result),
                ensure_ascii=False,
            ),
            flush=True,
        )

    return int(bool(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("log", type=Path)
    parser.add_argument("--vision", action="store_true")
    args = parser.parse_args()
    records = {r["tool"]: r for r in map(json.loads, args.log.read_text(encoding="utf-8").splitlines()) if "tool" in r}
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(
            HOME=tmp,
            ANDROMEDA_ENVIRONMENT="test",
            ANDROMEDA_DATA_DIR=tmp + "/data",
            ANDROMEDA_WORKSPACE=tmp + "/ws",
            ANDROMEDA_SECRETS_BACKEND="file",
            ANDROMEDA_OLLAMA_BASE_URL="http://127.0.0.1:11434",
        )
        raise SystemExit(check(Path(tmp), records, args.vision))
