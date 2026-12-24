"""RET-01..04 (maestro ver4.2 §10.1): política validada y auditada, purga idempotente, consentimiento de trazas caducable."""
import json
import time

import pytest

from app.core import retention as R


def test_ret01_valores_iniciales_del_maestro():
    p = R.RetentionPolicy()
    assert (p.trash_days, p.trace_content_days, p.audit_days, p.guest_days, p.backup_days) == (30, 7, 365, 30, 35)


@pytest.mark.parametrize("malo", [{"trash_days": 0}, {"trace_content_days": 8}, {"audit_days": 1}, {"trash_days": True},
                                  {"backup_days": 3.5}, {"guest_days": "30"}, {"nueva": 1}, {"memory_log_days": -1}])
def test_ret01_valores_invalidos_rechazados_y_nada_cambia(tmp_path, malo):
    with pytest.raises(R.RetentionError):
        R.save_policy(malo, tmp_path)
    assert not (tmp_path / R.POLICY_FILE).exists() and not (tmp_path / R.AUDIT_FILE).exists()


def test_ret01_cambio_valido_se_guarda_y_se_audita_sin_contenido(tmp_path):
    p = R.save_policy({"trash_days": 10}, tmp_path)
    assert p.trash_days == 10 and R.load_policy(tmp_path).trash_days == 10
    lin = json.loads((tmp_path / R.AUDIT_FILE).read_text().splitlines()[-1])
    assert lin["changed"] == ["trash_days"] and lin["after"] == {"trash_days": 10}
    from app.core.audit import AuditLog
    assert AuditLog(tmp_path, R.AUDIT_FILE).verify()[0] is True


def test_ret01_archivo_corrupto_o_invalido_cae_a_los_valores_por_defecto(tmp_path):
    (tmp_path / R.POLICY_FILE).write_text('{"trace_content_days": 999}')
    assert R.load_policy(tmp_path) == R.RetentionPolicy()
    (tmp_path / R.POLICY_FILE).write_text("{no json")
    assert R.load_policy(tmp_path) == R.RetentionPolicy()


def test_ret04_consentimiento_caduca_y_falla_cerrado():
    t0 = 1_000_000.0
    st = R.stamp_consent({R.TRACE_FLAG: True}, R.TRACE_FLAG, True, now=t0)
    assert R.trace_content_allowed(st, now=t0 + 6 * 86400) == (True, "vigente")
    assert R.trace_content_allowed(st, now=t0 + 7 * 86400) == (False, "caducado")
    assert R.trace_content_allowed({R.TRACE_FLAG: True}, now=t0) == (False, "sin_fecha_de_consentimiento")
    assert R.trace_content_allowed({R.TRACE_FLAG: True, R.TRACE_SINCE: t0 + 10**6}, now=t0)[0] is False
    assert R.trace_content_allowed({}, now=t0) == (False, "apagado")
    assert R.trace_content_allowed(st, R.RetentionPolicy(trace_content_days=0), now=t0)[1] == "politica_sin_contenido"
    assert R.TRACE_SINCE not in R.stamp_consent(st, R.TRACE_FLAG, False)          # apagar retira la fecha


def test_ret04_la_purga_apaga_el_flag_caducado_y_es_idempotente(tmp_path):
    ui = tmp_path / "ui_state.json"
    ui.write_text(json.dumps({R.TRACE_FLAG: True, R.TRACE_SINCE: int(time.time()) - 8 * 86400, "otro": 1}))
    assert R.expire_trace_consent(ui) == 1
    st = json.loads(ui.read_text())
    assert st[R.TRACE_FLAG] is False and st["otro"] == 1 and R.TRACE_SINCE not in st
    assert R.expire_trace_consent(ui) == 0


def test_ret04_trace_policy_no_guarda_contenido_con_consentimiento_caducado(tmp_path, monkeypatch):
    from app.core import flags
    from app.observability import store as st
    ui = tmp_path / "ui_state.json"
    s = type("S", (), {"memory_db_path": str(tmp_path / "m.db"), "trace_history_limit": 5, "trace_retention_days": 3})()
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("app.config.current", lambda: s)
    ui.write_text(json.dumps({R.TRACE_FLAG: True, R.TRACE_SINCE: int(time.time()) - 60}))
    flags._cache.clear()
    assert st.trace_policy()["content"] is True
    ui.write_text(json.dumps({R.TRACE_FLAG: True, R.TRACE_SINCE: int(time.time()) - 9 * 86400}))
    flags._cache.clear()
    pol = st.trace_policy()
    assert pol["content"] is False and pol["content_reason"] == "caducado"


def test_ret03_purga_idempotente_con_evidencia_sin_contenido(tmp_path):
    cola = [3]

    def tarea(p):
        n, cola[0] = cola[0], 0
        return n

    def rota(p):
        raise RuntimeError("contenido-secreto-canario")
    informe1 = R.run_purge(R.RetentionPolicy(), {"a": tarea, "b": rota}, tmp_path)
    assert informe1["purged"] == {"a": 3} and informe1["errors"] == [{"task": "b", "error": "RuntimeError"}]
    informe2 = R.run_purge(R.RetentionPolicy(), {"a": tarea}, tmp_path)
    assert informe2["purged"] == {"a": 0} and informe2["total"] == 0
    crudo = (tmp_path / R.AUDIT_FILE).read_text()
    assert "canario" not in crudo and crudo.count("\n") == 2


def test_ret03_default_tasks_con_memoria_real(tmp_path):
    import asyncio

    from app.memory import store as S
    m = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")
    try:
        i = asyncio.run(m.add_fact("x canario", decide=False))
        asyncio.run(m.delete(i))
        c = m._db()
        c.execute("UPDATE memory_log SET ts='2020-01-01T00:00:00Z'")
        c.commit()
        t = R.default_tasks(memory_store=m)
        assert R.run_purge(R.RetentionPolicy(), t, tmp_path)["purged"]["memory_log"] >= 1
        assert R.run_purge(R.RetentionPolicy(), t, tmp_path)["purged"]["memory_log"] == 0
    finally:
        m.close()
