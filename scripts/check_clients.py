"""Comprueba los clientes instalados con configuraciones desechables."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

cli = Path(__file__).resolve().parents[1] / "cli/andromeda_cli.py"
with tempfile.TemporaryDirectory() as tmp:
    env = dict(PATH=os.environ["PATH"], HOME=tmp, CODEX_HOME=tmp+"/codex",
               CLAUDE_CONFIG_DIR=tmp+"/claude", DISABLE_AUTOUPDATER="1",
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", NO_COLOR="1")
    Path(env["CODEX_HOME"]).mkdir()
    Path(env["CLAUDE_CONFIG_DIR"]).mkdir()
    for tool in ("codex", "claude"):
        def run(*args):
            return subprocess.run([tool, "mcp", *args], env=env, cwd=tmp, stdout=subprocess.PIPE,
                                  text=True, timeout=35, check=True).stdout
        run("add", "andromeda-studio", "--", sys.executable, str(cli), "studio", "mcp")
        result = run("get", "andromeda-studio")
        print(json.dumps({"client":tool, "registered": str(cli) in result,
                          "details":result[:550]}), flush=True)
        if str(cli) not in result:
            sys.exit(1)
