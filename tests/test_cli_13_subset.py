"""CLI 1.3 — -p/--output-format, códigos de salida, config por capas (C57), doctor, import, completion."""
import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _cli():
    spec = importlib.util.spec_from_file_location("andromeda_cli_13", ROOT / "cli" / "andromeda_cli.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def cli(tmp_path, monkeypatch):
    m = _cli()
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(m, "_data_dir", lambda: tmp_path / "data")
    return m


# ── configuración por capas ──
def test_capas_orden(cli):
    r = cli.resolve_config({"model": "u:1"}, {}, {"ANDROMEDA_MODEL": "e:1"}, {"model": "f:1"})
    assert r["values"]["model"] == "f:1" and r["sources"]["model"] == "opciones"
    r = cli.resolve_config({"model": "u:1"}, {}, {"ANDROMEDA_MODEL": "e:1"}, {})
    assert r["values"]["model"] == "e:1" and r["sources"]["model"] == "entorno"
    assert cli.resolve_config({"model": "u:1"})["sources"]["model"] == "usuario"


def test_proyecto_solo_endurece(cli):
    r = cli.resolve_config({"permission_mode": "accept-edits"}, {"permission_mode": "plan", "model": "x", "autostart": False})
    assert r["values"]["permission_mode"] == "plan" and r["values"]["autostart"] is False
    assert r["values"]["model"] is None                      # el proyecto no elige modelo
    assert any(k == "model" for _c, k, _m in r["ignored"])
    r = cli.resolve_config({"permission_mode": "plan"}, {"permission_mode": "accept-edits"})
    assert r["values"]["permission_mode"] == "plan"          # relajar se ignora
    assert any("endurecer" in m for _c, _k, m in r["ignored"])


def test_valores_invalidos_y_claves_desconocidas(cli):
    r = cli.resolve_config({"output_format": "xml", "nope": 1, "no_stream": "si"})
    assert r["values"]["output_format"] == "text" and len(r["ignored"]) == 3


def test_proyecto_no_confiable_no_se_carga(cli, tmp_path):
    proj = tmp_path / "p"; (proj / ".andromeda").mkdir(parents=True)
    (proj / ".andromeda" / "settings.json").write_text('{"permission_mode":"plan"}')
    assert cli.load_layers(proj)["project"] == {} and "no confiable" in cli.load_layers(proj)["project_state"]
    assert cli.load_layers(proj, trust=True)["project"] == {"permission_mode": "plan"}
    cli.trust_dir(proj)
    assert cli.is_trusted(proj) and cli.load_layers(proj)["project"]


def test_config_set_y_list(cli, capsys):
    assert cli.cmd_config(["set", "model", "qwen3:8b"]) == 0
    assert cli.cmd_config(["set", "output_format", "xml"]) == cli.EXIT_USAGE
    assert cli.cmd_config(["set", "zzz", "1"]) == cli.EXIT_USAGE
    capsys.readouterr()
    assert cli.cmd_config(["list", "--json"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["values"]["model"] == "qwen3:8b" and d["sources"]["model"] == "usuario"


# ── errores y salidas ──
def test_classify_error(cli):
    assert cli.classify_error("Connection refused") == cli.EXIT_UNAVAILABLE
    assert cli.classify_error("modelo no disponible") == cli.EXIT_UNAVAILABLE
    assert cli.classify_error("la respuesta quedó vacía") == cli.EXIT_ERROR


def test_stdin_tope(cli):
    s = io.StringIO("a" * 100)
    s.isatty = lambda: False
    txt, err = cli.read_stdin_capped(max_bytes=50, stream=s)
    assert err and "límite" in err
    s2 = io.StringIO("hola"); s2.isatty = lambda: False
    assert cli.read_stdin_capped(stream=s2) == ("hola", "")


class _Args:
    model = None; file = None; no_stream = False


def test_json_ok(cli, monkeypatch):
    monkeypatch.setattr(cli, "_get", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(cli, "_post", lambda *a, **k: {"response": "hola", "request_id": "r1", "latency_ms": 12, "models_used": {"x": "m:1"}})
    out = io.StringIO()
    assert cli.run_noninteractive(_Args(), "hi", "http://x", "json", out=out) == 0
    lineas = out.getvalue().strip().splitlines()
    assert len(lineas) == 1
    d = json.loads(lineas[0])
    assert d["type"] == "result" and d["result"] == "hola" and d["model"] == "m:1" and not d["is_error"]


def test_json_backend_caido_da_3(cli, monkeypatch):
    monkeypatch.setattr(cli, "_get", lambda *a, **k: {"error": "refused"})
    out = io.StringIO()
    assert cli.run_noninteractive(_Args(), "hi", "http://x", "json", out=out) == cli.EXIT_UNAVAILABLE
    d = json.loads(out.getvalue()); assert d["is_error"] and d["exit_code"] == 3


def test_stream_json_eventos_y_errores_sin_mezclar(cli, monkeypatch):
    monkeypatch.setattr(cli, "_get", lambda *a, **k: {"status": "ok", "version": "1.2.0"})
    monkeypatch.setattr(cli, "_runtime_info", lambda: {"api_version": 2})

    def falso(url, payload, on_token, on_complete, on_error):
        on_token("ho", None); on_token("la", None); on_complete({"latency_ms": 5})
    monkeypatch.setattr(cli, "_stream_post", falso)
    out = io.StringIO()
    assert cli.run_noninteractive(_Args(), "hi", "http://x", "stream-json", out=out) == 0
    ev = [json.loads(x) for x in out.getvalue().splitlines()]       # cada línea es JSON válido
    assert ev[0]["type"] == "system" and ev[0]["subtype"] == "init" and "stream-json" in ev[0]["capabilities"]
    assert [e["text"] for e in ev if e["type"] == "stream_event"] == ["ho", "la"]
    assert ev[-1]["type"] == "result" and ev[-1]["result"] == "hola"

    def malo(url, payload, on_token, on_complete, on_error):
        on_token("par", None); on_error("Connection refused")
    monkeypatch.setattr(cli, "_stream_post", malo)
    out = io.StringIO()
    assert cli.run_noninteractive(_Args(), "hi", "http://x", "stream-json", out=out) == 3
    ev = [json.loads(x) for x in out.getvalue().splitlines()]
    assert any(e["type"] == "error" and e["code"] == 3 for e in ev) and ev[-1]["is_error"]


# ── doctor ──
def test_doctor(cli, monkeypatch):
    def get(url, t=5):
        if url.endswith("/api/health"):
            return {"status": "ok", "ollama": {"reachable": True, "models_available": 2}}
        return {"version": "9.9.9"}
    res = {r["id"]: r for r in cli.run_doctor("http://x", get=get)}
    assert res["backend"]["status"] == "ok" and res["ollama"]["status"] == "ok" and res["version"]["status"] == "warn"
    caido = {r["id"]: r for r in cli.run_doctor("http://x", get=lambda u, t=5: {"error": "refused"})}
    assert caido["backend"]["status"] == "fail" and caido["backend"]["hint"]
    sin_modelos = {r["id"]: r for r in cli.run_doctor("http://x", get=lambda u, t=5: {"status": "ok", "ollama": {"reachable": True, "models_available": 0}})}
    assert sin_modelos["ollama"]["status"] == "warn"


def test_doctor_exit(cli, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_doctor", lambda u: [{"id": "backend", "status": "fail", "msg": "x", "hint": "h"}])
    assert cli.cmd_doctor(["--json"]) == 1
    monkeypatch.setattr(cli, "run_doctor", lambda u: [{"id": "path", "status": "warn", "msg": "x", "hint": ""}])
    assert cli.cmd_doctor(["--json"]) == 0


# ── import ──
def test_import_lee_instrucciones_y_avisa_de_lo_demas(cli, tmp_path):
    (tmp_path / "CLAUDE.md").write_text("Responde en español.")
    (tmp_path / ".mcp.json").write_text("{}")
    plan = cli.plan_import("claude", tmp_path, home=tmp_path / "h")
    assert "Responde en español." in plan["text"] and plan["not_imported"] and plan["files"]
    (tmp_path / ".cursorrules").write_text("usa tabs")
    assert "usa tabs" in cli.plan_import("cursor", tmp_path, home=tmp_path / "h")["text"]


def test_import_dry_run_no_escribe_y_no_pisa(cli, tmp_path, capsys):
    (tmp_path / "AGENTS.md").write_text("reglas")
    llamadas = []
    put = lambda u, d, *a: llamadas.append(d) or {"success": True}      # noqa: E731
    base = ["codex", "--path", str(tmp_path)]
    assert cli.cmd_import(base + ["--dry-run"], put=put, get=lambda *a: {"sources": []}) == 0 and not llamadas
    assert cli.cmd_import(base, put=put, get=lambda *a: {"sources": ["/w/ANDROMEDA.md"]}) == cli.EXIT_ERROR and not llamadas
    assert cli.cmd_import(base + ["--force"], put=put, get=lambda *a: {"sources": ["/w/ANDROMEDA.md"]}) == 0 and len(llamadas) == 1
    assert cli.cmd_import(base, put=put, get=lambda *a: {"error": "x"}) == cli.EXIT_UNAVAILABLE


def test_import_sin_archivos(cli, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli.Path, "home", classmethod(lambda c: tmp_path / "vacio"))
    assert cli.cmd_import(["gemini", "--path", str(tmp_path)]) == 0
    assert "No hay nada que importar" in capsys.readouterr().out


# ── completion ──
@pytest.mark.parametrize("sh", ["bash", "zsh", "fish", "powershell"])
def test_completion(cli, sh):
    txt = cli.completion_script(sh)
    assert "doctor" in txt and "completion" in txt


def test_completion_bash_sintaxis(cli, tmp_path):
    import shutil, subprocess
    if not shutil.which("bash"):
        pytest.skip("sin bash")
    f = tmp_path / "c.sh"; f.write_text(cli.completion_script("bash"))
    assert subprocess.run(["bash", "-n", str(f)]).returncode == 0                 # noqa: S603,S607


def test_cli_entero_exit_code_uso(cli):
    import subprocess
    r = subprocess.run([sys.executable, str(ROOT / "cli" / "andromeda_cli.py"), "completion", "nope"], capture_output=True, text=True)  # noqa: S603
    assert r.returncode == 2
    r = subprocess.run([sys.executable, str(ROOT / "cli" / "andromeda_cli.py"), "completion", "fish"], capture_output=True, text=True)  # noqa: S603
    assert r.returncode == 0 and "complete -c andromeda" in r.stdout


# ── modo agente ──
class _Fake:
    def __init__(self, eventos_por_poll, final=None):
        self.polls = list(eventos_por_poll); self.posted = []; self.final = final or {"text": "hecho"}

    def get(self, url, t=10):
        if url.endswith("/api/health"):
            return {"status": "ok"}
        if "/api/models/ollama" in url:
            return {"models": ["m:1"]}
        evs, st = self.polls.pop(0) if len(self.polls) > 1 else (self.polls[0][0] if False else [], "done")
        return {"status": st, "events": evs, "next": 1, "result": self.final if st == "done" else None, "checkpoint": 3}

    def post(self, url, data, t=10):
        self.posted.append((url.rsplit("/api/", 1)[1], data))
        return {"job_id": "j1"} if url.endswith("/api/agent/jobs") else {"success": True}


def _agent(cli, fake, fmt="json", mode="ask", ask=None):
    out = io.StringIO()
    code = cli.run_agent(_Args(), "haz algo", "http://x", fmt, mode, ask=ask, out=out, sleep=lambda s: None, get=fake.get, post=fake.post)
    return code, out.getvalue()


def test_agent_envia_modo_de_permisos_y_modelo(cli):
    for modo, api, m in (("ask", "ask", "act"), ("accept-edits", "accept_edits", "act"), ("plan", "plan", "plan")):
        f = _Fake([([], "done")])
        code, out = _agent(cli, f, mode=modo)
        body = f.posted[0][1]
        assert code == 0 and body["permission_mode"] == api and body["mode"] == m and body["model"] == "m:1"
        assert json.loads(out)["result"] == "hecho"


def test_agent_sin_terminal_deniega_toda_aprobacion(cli):
    ap = {"type": "approval", "id": "a1", "name": "write_file", "preview": "+x", "reason": "sobrescribe un archivo"}
    f = _Fake([([ap], "waiting_approval"), ([], "done")])
    code, out = _agent(cli, f)
    assert code == 0
    aprob = [d for u, d in f.posted if u.endswith("/approve")]
    assert aprob == [{"id": "a1", "allow": False}]
    d = json.loads(out)
    assert d["permission_denials"][0]["tool"] == "write_file" and d["permission_denials"][0]["interactive"] is False


def test_agent_con_terminal_pregunta_y_respeta_la_respuesta(cli):
    ap = {"type": "approval", "id": "a1", "name": "write_file", "preview": "+x", "reason": "r"}
    f = _Fake([([ap], "waiting_approval"), ([], "done")])
    vistos = []
    _agent(cli, f, ask=lambda n, p, r: vistos.append((n, p, r)) or True)
    assert vistos == [("write_file", "+x", "r")] and [d for u, d in f.posted if u.endswith("/approve")] == [{"id": "a1", "allow": True}]


def test_agent_errores_y_cancelacion(cli):
    class Caido(_Fake):
        def get(self, url, t=10):
            return {"error": "refused"}
    code, out = _agent(cli, Caido([([], "done")]))
    assert code == cli.EXIT_UNAVAILABLE and json.loads(out)["is_error"]

    class Roto(_Fake):
        def get(self, url, t=10):
            r = super().get(url, t)
            return {**r, "status": "error", "error": "RuntimeError: x"} if "/jobs/" in url else r
    assert _agent(cli, Roto([([], "done")]))[0] == cli.EXIT_ERROR

    class Interrumpido(_Fake):
        def get(self, url, t=10):
            if "/jobs/" in url:
                raise KeyboardInterrupt
            return super().get(url, t)
    f = Interrumpido([([], "done")])
    with pytest.raises(KeyboardInterrupt):
        _agent(cli, f)
    assert any(u.endswith("/cancel") for u, _d in f.posted)                      # no deja el agente trabajando


def test_agent_stream_json_solo_json(cli):
    ev = [{"type": "tool", "name": "read_file", "ok": True, "result": "SECRETO", "args": {"path": "x"}}]
    f = _Fake([(ev, "running"), ([], "done")])
    code, out = _agent(cli, f, fmt="stream-json")
    lineas = [json.loads(x) for x in out.splitlines()]
    assert lineas[0]["agent"] is True and lineas[-1]["type"] == "result"
    assert "SECRETO" not in out and "path" not in out                            # ni resultados ni argumentos de herramientas


def test_permission_mode_flag_y_proyecto(cli):
    assert cli.resolve_config({}, {}, {}, {"permission_mode": "plan"})["values"]["permission_mode"] == "plan"
    assert cli.resolve_config({"permission_mode": "plan"}, {}, {"ANDROMEDA_PERMISSION_MODE": "ask"})["values"]["permission_mode"] == "ask"
    assert cli.PERMISSION_API == {"ask": "ask", "accept-edits": "accept_edits", "dont-ask": "dont_ask", "plan": "plan"}


# ── importar skills y servidores MCP ──
def _skill(base, nombre="mi-skill", extra=None):
    d = base / ".claude" / "skills" / nombre
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {nombre}\ndescription: Hace algo útil\n---\nInstrucciones.\n")
    for k, v in (extra or {}).items():
        (d / k).write_text(v)
    return d


def test_parse_mcp_config_formatos(cli, tmp_path):
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"git": {"command": "uvx", "args": ["x==1"], "env": {"K": "secreto"}, "otro": 1}}}))
    r = cli.parse_mcp_config("claude", tmp_path / ".mcp.json")
    assert r == {"git": {"command": "uvx", "args": ["x==1"], "env": {"K": "secreto"}}}
    if sys.version_info >= (3, 11):
        (tmp_path / "c.toml").write_text('[mcp_servers.a]\ncommand = "npx"\nargs = ["-y", "p@1.0.0"]\n[mcp_servers.a.env]\nT = "v"\n')
        assert cli.parse_mcp_config("codex", tmp_path / "c.toml")["a"]["command"] == "npx"


def test_plan_detecta_mcp_y_skills(cli, tmp_path):
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"git": {"command": "uvx", "args": ["x==1"]}}}))
    _skill(tmp_path)
    plan = cli.plan_import("claude", tmp_path, home=tmp_path / "h")
    assert "git" in plan["mcp_servers"] and len(plan["skill_dirs"]) == 1


def test_zip_de_skill_no_sigue_enlaces_ni_pasa_del_tope(cli, tmp_path):
    import zipfile
    d = _skill(tmp_path)
    (tmp_path / "fuera.txt").write_text("SECRETO")
    try:
        (d / "enlace.txt").symlink_to(tmp_path / "fuera.txt")
    except OSError:
        pass
    z = cli.zip_skill_folder(d)
    nombres = zipfile.ZipFile(io.BytesIO(z)).namelist()
    assert "mi-skill/SKILL.md" in nombres and not any("enlace" in n for n in nombres)
    (d / "grande.bin").write_bytes(b"0" * 2000)
    with pytest.raises(ValueError):
        cli.zip_skill_folder(d, max_bytes=1000)


def test_import_sin_flags_no_toca_skills_ni_mcp(cli, tmp_path):
    (tmp_path / "CLAUDE.md").write_text("reglas")
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"git": {"command": "uvx", "args": ["x==1"]}}}))
    _skill(tmp_path)
    llamadas = []
    post = lambda u, d, *a: llamadas.append(u) or {}                                     # noqa: E731
    put = lambda u, d, *a: llamadas.append(u) or {"success": True}                       # noqa: E731
    assert cli.cmd_import(["claude", "--path", str(tmp_path)], put=put, post=post, get=lambda *a: {"sources": []}) == 0
    assert llamadas == [llamadas[0]] and llamadas[0].endswith("/api/agent/instructions")      # solo las instrucciones


def test_import_con_flags_envia_skills_validadas_y_mcp_desactivado(cli, tmp_path):
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"git": {"command": "uvx", "args": ["x==1"], "env": {"K": "v"}}}}))
    _skill(tmp_path)
    vistos = []

    def post(u, d, *a):
        vistos.append((u.rsplit("/api/", 1)[1], d))
        return {"ok": True, "scripts": []} if u.endswith("/validate") else {"installed": True, "id": "mi-skill"} if u.endswith("/import") else {"added": ["imp-claude-git"], "skipped": []}
    assert cli.cmd_import(["claude", "--path", str(tmp_path), "--skills", "--mcp"], post=post, put=lambda *a: {"success": True}, get=lambda *a: {"sources": []}) == 0
    rutas = [r for r, _ in vistos]
    assert rutas == ["skills/validate", "skills/import", "mcp/imported"]                 # primero se valida, luego se instala
    assert vistos[2][1]["source"] == "claude" and "git" in vistos[2][1]["servers"]


def test_import_skill_invalida_no_se_instala(cli, tmp_path):
    _skill(tmp_path)
    vistos = []

    def post(u, d, *a):
        vistos.append(u)
        return {"ok": False, "errors": ["falta description"]}
    code = cli.cmd_import(["claude", "--path", str(tmp_path), "--skills"], post=post, put=lambda *a: {"success": True}, get=lambda *a: {"sources": []})
    assert code == cli.EXIT_ERROR and not any(u.endswith("/skills/import") for u in vistos)


def test_import_dry_run_con_flags_no_envia_nada(cli, tmp_path):
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"git": {"command": "uvx", "args": ["x==1"]}}}))
    llamadas = []
    cli.cmd_import(["claude", "--path", str(tmp_path), "--mcp", "--dry-run"], post=lambda *a: llamadas.append(a) or {}, get=lambda *a: llamadas.append(a) or {})
    assert llamadas == []


def test_mcp_list_approve_remove(cli, capsys, monkeypatch):
    srv = {"id": "imp-claude-git", "command": ["uvx", "x==1"], "fingerprint": "abc", "approved": False, "pin": "pinned", "warnings": []}
    get = lambda *a: {"servers": [srv]}                                                  # noqa: E731
    posts = []
    post = lambda u, d, *a: posts.append((u, d)) or {"approved": d["fingerprint"] == "abc"}   # noqa: E731
    assert cli.cmd_mcp(["list"], get=get) == 0 and "imp-claude-git" in capsys.readouterr().out
    assert cli.cmd_mcp(["approve", "imp-claude-git", "--fingerprint", "abc"], get=get, post=post) == 0
    assert cli.cmd_mcp(["approve", "imp-claude-git", "--fingerprint", "zzz"], get=get, post=post) == cli.EXIT_ERROR
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False, raising=False)
    assert cli.cmd_mcp(["approve", "imp-claude-git"], get=get, post=post) == cli.EXIT_USAGE            # sin terminal no hay aprobación implícita
    assert cli.cmd_mcp(["approve", "nope"], get=get, post=post) == cli.EXIT_USAGE
    sin_ver = {**srv, "pin": "unpinned"}
    assert cli.cmd_mcp(["approve", "imp-claude-git", "--fingerprint", "abc"], get=lambda *a: {"servers": [sin_ver]}, post=post) == cli.EXIT_ERROR
    assert cli.cmd_mcp(["remove", "imp-claude-git"], get=get, delete=lambda u: {"deleted": 1}) == 0
