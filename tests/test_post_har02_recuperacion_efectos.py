"""POST-HAR-02: recuperar sin duplicar efectos. Confirmado / fallido / desconocido son estados distintos; nada que pueda haber
tenido efecto externo se repite solo; cancelar con una petición en curso deja el efecto como DESCONOCIDO."""
from app.agent.resume import interrupted_runs, replay_class, resume_message, unresolved_effects


def _ev(*items, run="r1"):
    return [{"run_id": run, "seq": i, "type": t, "payload": p} for i, (t, p) in enumerate(items, 1)]


S = ("state_change", {"state": "started"})


def _ini(name, cid, replay="unsafe", target="x"):
    return ("tool_call_started", {"name": name, "call_id": cid, "target": target, "replay": replay})


def _fin(name, cid, ok=True):
    return ("tool_call_finished", {"name": name, "call_id": cid, "ok": ok})


def test_respuesta_perdida_tras_un_envio_no_se_repite():
    run = interrupted_runs(_ev(S, _ini("send_email", "c1", target="a@example.test")))[0]
    assert [c["state"] for c in run["pending"]] == ["unknown"] and run["blocked"]
    msg = resume_message(run)
    assert "NO la repitas" in msg and "send_email" in msg


def test_caida_antes_de_persistir_confirmacion_de_mcp_externo_es_desconocida_y_bloqueada():
    assert replay_class("mcp__srv__crear_ticket", read_only=False, external=True) == "unsafe"
    run = interrupted_runs(_ev(S, _ini("mcp__srv__crear_ticket", "c1")))[0]
    assert run["blocked"] and run["pending"][0]["state"] == "unknown"


def test_fallido_confirmado_no_se_presenta_como_completado():
    run = interrupted_runs(_ev(S, _ini("write_file", "c1", "ask"), _fin("write_file", "c1", ok=False),
                               _ini("send_email", "c2"), _fin("send_email", "c2", ok=True), _ini("move", "c3")))[0]
    estados = {c["name"]: c["state"] for c in run["completed"] + run["pending"]}
    assert estados == {"write_file": "failed", "send_email": "confirmed", "move": "unknown"}
    msg = resume_message(run)
    assert "ERROR" in msg and "Ya completado: send_email" in msg and "write_file" not in msg.split("Ya completado:")[1].split("\n")[0]


def test_cancelar_con_peticion_externa_en_curso_deja_efecto_desconocido():
    evs = _ev(S, _ini("send_email", "c1"), _ini("read_file", "c2", "safe"), ("state_change", {"state": "cancelled"}))
    assert interrupted_runs(evs) == []                              # no es «interrumpida»: está cancelada…
    u = unresolved_effects(evs)                                     # …pero el envío puede haber ocurrido
    assert [(c["name"], c["state"]) for c in u] == [("send_email", "unknown")]      # la lectura no cuenta


def test_ejecucion_terminada_bien_no_deja_nada_sin_resolver():
    evs = _ev(S, _ini("send_email", "c1"), _fin("send_email", "c1"), ("state_change", {"state": "done"}))
    assert unresolved_effects(evs) == []


def test_ejecuciones_distintas_no_se_mezclan():
    evs = _ev(S, _ini("send_email", "c1"), ("state_change", {"state": "cancelled"}), run="a") + \
          _ev(S, _ini("send_email", "c1"), _fin("send_email", "c1"), ("state_change", {"state": "cancelled"}), run="b")
    assert [c["run_id"] for c in unresolved_effects(evs)] == ["a"]
