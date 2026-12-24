"""1.4 §9.7 — `andromeda eval`: reglas deterministas, repeticiones, base de comparación y errores de infraestructura."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cli"))
import andromeda_cli as cli  # noqa: E402


def suite(*tasks):
    return {"name": "t", "tasks": list(tasks)}


def T(i, checks, kind="chat", prompt="p"):
    return {"id": i, "kind": kind, "prompt": prompt, "checks": checks}


def test_reglas():
    t = T("a", [{"contains": "PONG"}, {"not_contains": "error"}, {"max_chars": 10}])
    assert cli.score_task(t, "pong", [])["passed"]
    r = cli.score_task(t, "pong error muy largo", [])
    assert not r["passed"] and len(r["failed"]) == 2
    assert cli.score_task(T("b", [{"regex": r"^\d+$"}]), "391", [])["passed"]
    assert not cli.score_task(T("b", [{"regex": r"^\d+$"}]), "x391", [])["passed"]
    assert cli.score_task(T("c", [{"tool_called": "list_dir"}, {"max_tool_calls": 2}]), "", ["list_dir"])["passed"]
    assert not cli.score_task(T("c", [{"tool_not_called": "run_command"}]), "", ["run_command"])["passed"]
    assert not cli.score_task(T("d", [{"min_chars": 5}]), "ab", [])["passed"]


def test_validacion():
    assert cli.validate_suite(suite(T("a", [{"contains": "x"}]))) == []
    malas = [
        {}, {"tasks": []}, {"tasks": ["x"]},
        suite({"id": "a", "prompt": "p", "checks": []}),
        suite(T("a", [{"nope": 1}])), suite(T("a", [{"contains": "x", "regex": "y"}])),
        suite(T("a", [{"regex": "("}])), suite(T("a", [{"max_chars": -1}])), suite(T("a", [{"max_chars": True}])),
        suite(T("a", [{"contains": "x"}]), T("a", [{"contains": "x"}])), suite(T("a", [{"contains": "x"}], kind="otro")),
        suite(T("a", [{"contains": 5}])),
    ]
    for m in malas:
        assert cli.validate_suite(m), m


def test_suite_integrada_es_valida():
    for s in cli.BUILTIN_SUITES.values():
        assert cli.validate_suite(s) == []


def fake(respuestas, tools=()):
    """Backend simulado: /api/chat devuelve la siguiente respuesta; el agente emite `tools`."""
    it = iter(respuestas)
    estado = {"posts": []}

    def post(url, data, timeout=0):
        estado["posts"].append((url, data))
        if url.endswith("/api/chat"):
            r = next(it)
            return r if isinstance(r, dict) else {"response": r}
        if url.endswith("/api/agent/jobs"):
            return {"job_id": "j1"}
        return {}

    def get(url, timeout=0):
        if "/api/agent/jobs/j1" in url:
            return {"status": "done", "next": 1, "events": [{"type": "tool", "name": n} for n in tools],
                    "result": {"text": "París"}}
        return {}
    return get, post, estado


def test_run_eval_repite_y_calcula_tasa():
    get, post, _ = fake(["pong", "nope", "pong", "pong"])
    r = cli.run_eval("http://x", suite(T("a", [{"contains": "pong"}])), "m", repeat=4, get=get, post=post, sleep=lambda s: None)
    assert r["tasks"][0]["pass_rate"] == 0.75 and r["summary"]["passed"] == 3 and r["summary"]["runs"] == 4


def test_agente_en_modo_plan_y_herramientas_contadas():
    get, post, st = fake([], tools=["list_dir", "read_file"])
    s = suite(T("a", [{"tool_called": "list_dir"}, {"contains": "París"}, {"max_tool_calls": 2}], kind="agent"))
    r = cli.run_eval("http://x", s, "m", get=get, post=post, sleep=lambda s: None)
    assert r["tasks"][0]["pass_rate"] == 1 and r["tasks"][0]["runs"][0]["tools"] == ["list_dir", "read_file"]
    body = next(d for u, d in st["posts"] if u.endswith("/api/agent/jobs"))
    assert body["mode"] == "plan" and body["permission_mode"] == "plan"


def test_aprobaciones_se_deniegan():
    estado = {"posts": []}

    def post(url, data, timeout=0):
        estado["posts"].append((url, data))
        return {"job_id": "j1"} if url.endswith("/jobs") else {}

    def get(url, timeout=0):
        return {"status": "done", "next": 1, "events": [{"type": "approval", "id": "a1", "name": "write_file"}], "result": {"text": ""}}
    cli.run_eval("http://x", suite(T("a", [{"max_chars": 5}], kind="agent")), "m", get=get, post=post, sleep=lambda s: None)
    ap = [d for u, d in estado["posts"] if u.endswith("/approve")]
    assert ap == [{"id": "a1", "allow": False}]


def test_error_de_infraestructura_no_cuenta_como_fallo_del_modelo():
    get, post, _ = fake([{"error": "ollama_down", "message": "sin Ollama"}])
    r = cli.run_eval("http://x", suite(T("a", [{"contains": "x"}])), "m", get=get, post=post, sleep=lambda s: None)
    run = r["tasks"][0]["runs"][0]
    assert run["error"] == "sin Ollama" and run["failed"] == [] and r["tasks"][0]["errors"] == 1


def test_only_filtra():
    get, post, _ = fake(["x"])
    r = cli.run_eval("http://x", suite(T("a", [{"contains": "x"}]), T("b", [{"contains": "x"}])), "m", only=["b"], get=get, post=post)
    assert [t["id"] for t in r["tasks"]] == ["b"]


def test_comparacion():
    cur = {"tasks": [{"id": "a", "pass_rate": 0.5}, {"id": "b", "pass_rate": 1.0}, {"id": "n", "pass_rate": 0.0}]}
    base = {"tasks": [{"id": "a", "pass_rate": 1.0}, {"id": "b", "pass_rate": 0.5}]}
    c = cli.compare_eval(cur, base)
    assert [r["id"] for r in c["regressions"]] == ["a"] and [r["id"] for r in c["improvements"]] == ["b"]
    assert cli.compare_eval(cur, base, tolerance=0.5)["regressions"] == []


def test_cmd_eval_guarda_y_sale_1_en_regresion(tmp_path, capsys):
    s = tmp_path / "s.json"
    s.write_text(json.dumps(suite(T("a", [{"contains": "pong"}]))), encoding="utf-8")
    base = tmp_path / "base.json"
    base.write_text(json.dumps({"tasks": [{"id": "a", "pass_rate": 1.0}]}), encoding="utf-8")
    out = tmp_path / "res.json"
    get, post, _ = fake(["otra cosa"])
    g = lambda url, timeout=0: {"status": "ok"} if url.endswith("/health") else get(url, timeout)  # noqa: E731
    code = cli.cmd_eval([str(s), "-m", "m", "--baseline", str(base), "--out", str(out)], get=g, post=post, sleep=lambda x: None)
    assert code == cli.EXIT_ERROR
    guardado = json.loads(out.read_text(encoding="utf-8"))
    assert guardado["summary"]["passed"] == 0 and guardado["comparison"]["regressions"][0]["id"] == "a"
    assert "regresión" in capsys.readouterr().out


def test_cmd_eval_ok_y_json(tmp_path, capsys):
    s = tmp_path / "s.json"
    s.write_text(json.dumps(suite(T("a", [{"contains": "pong"}]))), encoding="utf-8")
    get, post, _ = fake(["pong"])
    g = lambda url, timeout=0: {"status": "ok"} if url.endswith("/health") else get(url, timeout)  # noqa: E731
    assert cli.cmd_eval([str(s), "-m", "m", "--json", "--out", str(tmp_path / "r.json")], get=g, post=post) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["summary"]["pass_rate"] == 1.0


def test_cmd_eval_uso_incorrecto(tmp_path, capsys):
    assert cli.cmd_eval(["no-existe.json", "-m", "m"]) == cli.EXIT_USAGE
    s = tmp_path / "s.json"
    s.write_text('{"tasks": [{"id": "a"}]}', encoding="utf-8")
    assert cli.cmd_eval([str(s), "-m", "m"]) == cli.EXIT_USAGE
    s.write_text(json.dumps(suite(T("a", [{"contains": "x"}]))), encoding="utf-8")
    assert cli.cmd_eval([str(s), "-m", "m", "--only", "zzz"]) == cli.EXIT_USAGE


def test_backend_caido_devuelve_3(tmp_path):
    s = tmp_path / "s.json"
    s.write_text(json.dumps(suite(T("a", [{"contains": "x"}]))), encoding="utf-8")
    assert cli.cmd_eval([str(s), "-m", "m"], get=lambda u, t=0: {"error": "x"}, post=lambda *a, **k: {}) == cli.EXIT_UNAVAILABLE


def test_todo_en_error_devuelve_3(tmp_path):
    s = tmp_path / "s.json"
    s.write_text(json.dumps(suite(T("a", [{"contains": "x"}]))), encoding="utf-8")
    code = cli.cmd_eval([str(s), "-m", "m", "--out", str(tmp_path / "o.json")], get=lambda u, t=0: {"status": "ok"},
                        post=lambda u, d, t=0: {"error": "caido", "message": "caído"})
    assert code == cli.EXIT_UNAVAILABLE


def test_registrado_como_subcomando():
    assert "eval" in cli.CAPABILITIES and "eval" in cli.SUBCOMMANDS
