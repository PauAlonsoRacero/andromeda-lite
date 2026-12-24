"""Cadena de lecturas con Gemma local y el registro real en un directorio temporal."""

import json
import os
import random
import tempfile
import time
from pathlib import Path
from urllib.request import build_opener, ProxyHandler, Request

import ollama_catalog  # añade backend a la ruta de importación


def run(tmp):
    os.environ.update(HOME=tmp, ANDROMEDA_DATA_DIR=tmp, ANDROMEDA_SECRETS_BACKEND="file")
    from app.agent.permission_matrix import registro_completo
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace

    root = Path(tmp).resolve()
    ctx = ToolContext(Workspace(root=root))
    registry = registro_completo()
    names = [f"p{i}.txt" for i in random.Random(21).sample(range(1000), 16)]
    for i, name in enumerate(names):
        (root / name).write_text("Siguiente archivo " + names[i + 1] if i + 1 < len(names) else "FIN resultado 47519")
    messages = [
        dict(
            role="user",
            content=f"Lee {names[0]} con read_file. En cada turno llama una vez a read_file con el siguiente archivo indicado. Continúa hasta FIN y entonces responde solo con el resultado numérico.",
        )
    ]
    http = build_opener(ProxyHandler({}))
    start = time.monotonic()
    for i in range(len(names) + 1):
        payload = dict(
            model="gemma4:12b",
            stream=False,
            think=False,
            tools=[registry.get("read_file").schema()],
            messages=messages,
            options=dict(temperature=0, num_ctx=16384, num_predict=120),
        )
        request = Request(
            "http://127.0.0.1:11434/api/chat", json.dumps(payload).encode(), {"Content-Type": "application/json"}
        )
        with http.open(request, timeout=100) as response:
            msg = json.load(response)["message"]
        calls = msg.get("tool_calls") or []
        if i == len(names):
            ok = not calls and msg["content"].strip() == "47519"
        else:
            expected = dict(path=names[i])
            ok = (
                len(calls) == 1
                and calls[0]["function"]["name"] == "read_file"
                and calls[0]["function"]["arguments"] == expected
            )
        print(json.dumps(dict(turn=i + 1, ok=ok, elapsed=round(time.monotonic() - start, 3))), flush=True)
        if not ok:
            raise SystemExit(1)
        if i < len(names):
            messages.extend(
                [msg, dict(role="tool", tool_name="read_file", content=str(registry.call("read_file", expected, ctx)))]
            )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(tmp)
