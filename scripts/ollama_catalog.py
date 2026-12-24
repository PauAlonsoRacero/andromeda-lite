"""Contrato nativo de cada herramienta en Ollama. No ejecuta acciones generadas."""

import argparse
import json
import os
from pathlib import Path
import tempfile
import sys
import time
from urllib.request import build_opener, ProxyHandler, Request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
CASES = {
    "apply_patch": dict(path="base.txt", patch="@@ -1 +1 @@\n-azul\n+verde\n"),
    "artifact_check": dict(id="abc123456789"),
    "artifact_create": dict(type="docs", title="Marte"),
    "artifact_export": dict(id="abc123456789", format="md", path="marte.md"),
    "artifact_patch": dict(
        id="abc123456789", base_revision=1, ops=[dict(op="set", path="/blocks/0/text", value="Marte")]
    ),
    "artifact_read": dict(id="abc123456789"),
    "artifact_templates": dict(type="docs"),
    "env_create_blueprint": dict(
        blueprint=dict(env_type="slides", title="Marte", sections=[dict(layout_id="hero", title="Marte")]), theme="swiss_minimal"
    ),
    "env_inspect": dict(id="abc123456789"),
    "env_patch_section": dict(id="abc123456789", section="s1", content=dict(title="Marte")),
    "env_visual_check": dict(id="abc123456789"),
    "buscar_en_documentos": dict(consulta="Marte"),
    "cli": dict(command="git --version"),
    "command_output": {},
    "command_stop": dict(id="demo01"),
    "context_stats": {},
    "copy": dict(src="base.txt", dst="copia.txt"),
    "create_document": dict(
        path="nota.docx",
        spec=dict(version=1, format="docx", title="Marte", blocks=[dict(type="paragraph", text="Planeta rojo")]),
    ),
    "create_presentation": dict(path="marte.pptx", content="# Marte\nPlanetas\n## Datos\n- Rojo"),
    "current_time": {},
    "delete": dict(path="borrar.txt"),
    "edit_file": dict(path="base.txt", find="azul", replace="verde"),
    "edit_memory": dict(label="color", op="update", texto="Color verde"),
    "fetch_url": dict(url="https://example.org/"),
    "find_files": dict(pattern="*.py"),
    "find_symbol": dict(name="sumar"),
    "generate_image": dict(prompt="Un paisaje de Marte"),
    "grafo_proyecto": dict(accion="resumen"),
    "grep_en_documentos": dict(patron="Marte"),
    "leer_documento": dict(archivo="planetas.txt"),
    "list_dir": dict(path="."),
    "memory_create": dict(path="progress.md", file_text="Color azul"),
    "memory_edit": dict(old="Color azul", new="Color verde"),
    "memory_forget": dict(query="turquesa"),
    "memory_read": dict(path=""),
    "memory_replace": dict(path="progress.md", old_str="azul", new_str="verde"),
    "memory_search": dict(query="turquesa"),
    "memory_view": dict(path="progress.md"),
    "memory_write": dict(line="Prefiere ejemplos de color turquesa"),
    "move": dict(src="copia.txt", dst="final.txt"),
    "query_data": dict(path="datos.csv", sql="SELECT SUM(n) AS total FROM data"),
    "read_doc_chunk": dict(id="d1a2b3c4"),
    "read_document": dict(path="planetas.txt"),
    "read_file": dict(path="base.txt"),
    "read_image": dict(path="muestra.png"),
    "read_symbol": dict(path="suma.py", name="sumar"),
    "read_tool_result": dict(id="demo01"),
    "run_analysis": dict(script="print(17+25)"),
    "run_command": dict(command="pwd"),
    "search_chats": dict(query="Marte"),
    "search_docs": dict(query="Marte"),
    "search_files": dict(query="sumar"),
    "subagent_run": dict(name="lector", task="Resume el texto", context="Marte es rojo"),
    "thread_checklist": dict(text="Suma\n\n✓ Leer\n✱ Verificar suma"),
    "thread_decision": dict(
        question="Usar azul o verde?",
        options=[dict(label="Azul", consequence="Color oscuro"), dict(label="Verde", consequence="Color claro")],
        recommended=0,
        reason="Contraste",
    ),
    "thread_inbox": {},
    "thread_list": {},
    "thread_read": dict(thread_id="t_demo01"),
    "thread_rename": dict(title="Suma"),
    "thread_spawn": dict(title="Suma", task="Revisar suma.py"),
    "thread_status": dict(state="review_ready"),
    "thread_tell": dict(to="coordinator", text="Revisado"),
    "update_plan": dict(items=[dict(text="Leer datos", status="pending")]),
    "web_search": dict(query="Marte NASA"),
    "write_file": dict(path="nueva.txt", content="Marte"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="gemma4:12b")
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--only", nargs="+", choices=sorted(CASES))
    parser.add_argument("--pool", type=int, default=1, choices=[1, 8, 61])
    args = parser.parse_args()
    base = "http://127.0.0.1:11434/api/"
    http = build_opener(ProxyHandler({}))
    installed = json.load(http.open(base + "tags", timeout=10))["models"]
    model = next(m for m in installed if m["name"] == args.model and not m.get("remote_host"))

    def log(**row):
        print(json.dumps(row, ensure_ascii=False), flush=True)

    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(ANDROMEDA_DATA_DIR=tmp, ANDROMEDA_WORKSPACE=tmp, ANDROMEDA_SECRETS_BACKEND="file")
        from app.agent.permission_matrix import registro_completo
        from app.agent.coerce import validate_args

        reg = registro_completo()
        names = sorted(reg.names())
        assert set(names) == set(CASES)
        log(model=args.model, digest=model["digest"], pool=args.pool, ollama=json.load(http.open(base + "version")))
        start = time.monotonic()
        failures = 0
        for rnd in range(args.rounds):
            for name in args.only or names:
                expected = CASES[name]
                i = names.index(name)
                batch = [
                    reg.get(names[j % len(names)]).schema()
                    for j in range(i - i % args.pool, i - i % args.pool + args.pool)
                ]
                prompt = (
                    f"Invoca exactamente una vez {name} con estos argumentos JSON exactos, sin añadir campos: "
                    + json.dumps(expected, ensure_ascii=False)
                )
                payload = dict(
                    model=args.model,
                    stream=False,
                    think=False,
                    tools=batch,
                    messages=[dict(role="user", content=prompt)],
                    options=dict(temperature=0, num_ctx=16384, num_predict=320, seed=19 + rnd),
                )
                t = time.monotonic()
                row = dict(tool=name, cycle=rnd + 1, valid=False, exact=False)
                try:
                    r = json.load(
                        http.open(
                            Request(base + "chat", json.dumps(payload).encode(), {"Content-Type": "application/json"}),
                            timeout=100,
                        )
                    )
                    calls = r["message"].get("tool_calls") or []
                    call = calls[0]["function"] if len(calls) == 1 else {}
                    vals = call.get("arguments")
                    issues = validate_args(name, reg.get(name).parameters, vals) if isinstance(vals, dict) else ["type"]
                    valid = (
                        call.get("name") == name
                        and not issues
                        and all(k in vals for k in reg.get(name).parameters.get("required", []))
                    )
                    row.update(
                        valid=valid,
                        exact=valid and vals == expected,
                        called=call.get("name"),
                        args=vals,
                        tokens=r.get("eval_count"),
                        input=r.get("prompt_eval_count"),
                        eval_ns=r.get("eval_duration"),
                    )
                except Exception as exc:
                    row["error"] = str(exc)[:155]
                failures += int(not row["exact"])
                log(**row, s=round(time.monotonic() - t, 3), elapsed=round(time.monotonic() - start, 2))
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
