"""CC-26 (C4): paridad con `-p` en `andromeda run`: salida estructurada con esquema, --max-turns, denegar en lugar de preguntar,
SIGTERM -> 143 cancelando el trabajo y tope de espera. Backend falso; nada de red ni de modelo real."""
import io
import json
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "cli"))
import andromeda_cli as cli  # noqa: E402


def falso(eventos, status="done", texto="hecho"):
    enviados = []

    def get(url, timeout=0):
        if url.endswith("/api/health"):
            return {"status": "ok"}
        if "/api/agent/jobs/" in url:
            return {"status": status, "events": eventos, "next": len(eventos), "result": {"text": texto}}
        return {}

    def post(url, body=None, timeout=0):
        enviados.append((url, body))
        return {"job_id": "j1"} if url.endswith("/api/agent/jobs") else {}
    return get, post, enviados


def correr(argv, get, post):
    out = io.StringIO()
    code = cli.cmd_run(argv, get=get, post=post, out=out, sleep=lambda s: None)
    return code, out.getvalue()


ESQ = json.dumps({"type": "object", "required": ["n", "tags"], "additionalProperties": False,
                  "properties": {"n": {"type": "integer", "minimum": 1}, "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 2}}})


def test_esquema_valido_devuelve_structured_output():
    get, post, env = falso([], texto='```json\n{"n": 3, "tags": ["a"]}\n```')
    code, out = correr(["x", "--model", "m", "--output-format", "json", "--json-schema", ESQ], get, post)
    d = json.loads(out.strip().splitlines()[-1])
    assert code == 0 and d["structured_output"] == {"n": 3, "tags": ["a"]} and not d["is_error"]
    assert "esquema" in env[0][1]["messages"][0]["content"]          # el esquema viaja en el prompt, no se confía en el modelo


@pytest.mark.parametrize("texto", ['{"n": 0, "tags": []}', '{"n": 1, "tags": [], "extra": 1}', "no es json", '{"n": "1", "tags": []}', '[1]'])
def test_esquema_invalido_sale_con_error(texto):
    get, post, _ = falso([], texto=texto)
    code, out = correr(["x", "--model", "m", "--json", "--json-schema", ESQ], get, post)
    d = json.loads(out.strip().splitlines()[-1])
    assert code == 1 and d["is_error"] and "estructurada" in d["errors"][0]


def test_esquema_con_ref_se_rechaza_no_se_ignora():
    get, post, _ = falso([], texto='{"a": 1}')
    code, out = correr(["x", "--model", "m", "--json", "--json-schema", '{"$ref": "http://x"}'], get, post)
    assert code == 1 and "no admitida" in out


def test_esquema_ilegible_es_uso_incorrecto(tmp_path):
    get, post, env = falso([])
    code, _ = correr(["x", "--model", "m", "--json", "--json-schema", str(tmp_path / "no.json")], get, post)
    assert code == 2 and not env                                    # ni siquiera se crea el trabajo


def test_max_turns_va_al_backend_y_el_tope_es_error_visible():
    get, post, env = falso([{"type": "stopped", "reason": "rounds"}], texto="a medias")
    code, out = correr(["x", "--model", "m", "--max-turns", "3", "--json"], get, post)
    d = json.loads(out.strip().splitlines()[-1])
    assert env[0][1]["max_rounds"] == 3
    assert code == 3 and d["is_error"] and d["subtype"] == "error_max_turns" and d["stop_reason"] == "rounds"


def test_max_turns_invalido():
    get, post, env = falso([])
    assert correr(["x", "--model", "m", "--max-turns", "0"], get, post)[0] == 2 and not env


def test_permission_prompts_none_deniega_sin_preguntar_ni_esperar():
    get, post, env = falso([{"type": "approval", "id": "a", "name": "run_command", "preview": "rm"}])
    preguntas = []
    cli_ask = cli._terminal_ask
    cli._terminal_ask = lambda *a: preguntas.append(a) or True       # si se llamara, aprobaría: no debe llamarse
    try:
        code, out = correr(["borra", "--model", "m", "--permission-prompts", "none", "--json"], get, post)
    finally:
        cli._terminal_ask = cli_ask
    d = json.loads(out.strip().splitlines()[-1])
    assert not preguntas and code == 2
    assert [b["allow"] for u, b in env if u.endswith("/approve")] == [False]
    assert d["permission_denials"] and d["permission_denials"][0]["interactive"] is False


def test_tope_de_tiempo_cancela_y_sale_con_3(monkeypatch):
    def get(url, timeout=0):
        return {"status": "ok"} if url.endswith("/api/health") else {"status": "running", "events": [], "next": 0}
    env = []
    def post(url, body=None, timeout=0):
        env.append(url)
        return {"job_id": "j1"} if url.endswith("/api/agent/jobs") else {}
    t = iter([0.0, 0.0, 0.0, 5000.0, 5000.0, 5000.0, 5000.0])
    monkeypatch.setattr(cli.time, "monotonic", lambda: next(t, 9999.0))
    code, out = correr(["x", "--model", "m", "--max-budget-seconds", "10", "--json"], get, post)
    assert code == 3 and any(u.endswith("/cancel") for u in env) and "tope de tiempo" in out


def test_sigterm_cancela_el_trabajo_y_emite_143():
    env = []
    def get(url, timeout=0):
        if url.endswith("/api/health"):
            return {"status": "ok"}
        raise SystemExit(cli.EXIT_SIGTERM)                          # lo que lanza el manejador de SIGTERM
    def post(url, body=None, timeout=0):
        env.append(url)
        return {"job_id": "j1"} if url.endswith("/api/agent/jobs") else {}
    out = io.StringIO()
    with pytest.raises(SystemExit) as e:
        cli.cmd_run(["x", "--model", "m", "--json"], get=get, post=post, out=out, sleep=lambda s: None)
    assert e.value.code == 143 and any(u.endswith("/cancel") for u in env)
    assert json.loads(out.getvalue().strip().splitlines()[-1])["exit_code"] == 143


def test_sigterm_real_del_proceso_da_143(tmp_path):
    """Proceso real: el manejador de SIGTERM del CLI sale con 143."""
    guion = tmp_path / "g.py"
    guion.write_text(textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, {str(RAIZ / 'cli')!r})
        import andromeda_cli as c
        c._install_signals()
        print("listo", flush=True)
        time.sleep(30)
    """), encoding="utf-8")
    p = subprocess.Popen([sys.executable, str(guion)], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "listo"
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=20) == 143


def test_validador_de_esquema_casos_basicos():
    assert cli.check_schema({"a": 1}, {"type": "object", "required": ["a"]}) == []
    assert cli.check_schema(True, {"type": "integer"})
    assert cli.check_schema(1.5, {"type": "number", "maximum": 1})
    assert cli.check_schema("x", {"enum": ["y"]})
