"""MAS-14 (parcial): ModeRegistry + plantillas M01, M03 y M10 sobre el motor común (entradas, estados, salida)."""
import pytest

from app.agent import mas_modes as mm
from app.agent.mas_board import Blackboard
from app.agent.mas_modes import ModeError, ModeTracker, SourceUnavailable


# ── registro ────────────────────────────────────────────────────────────────
def test_registro_declara_m00_a_m13_y_solo_ejecuta_lo_implementado():
    assert [m for m in mm.MODES] == ["M00"] + [f"M{n:02d}" for n in range(1, 14)]
    assert {k for k, m in mm.MODES.items() if m.status == "IMPLEMENTADO"} == {"M01", "M03", "M10"}
    for k in ("M02", "M08", "M13"):
        with pytest.raises(ModeError, match="no tiene ejecutor"):
            mm.start(k)
    assert mm.MODES["M08"].status == "BLOQUEADO" and mm.MODES["M05"].status == "PROPUESTA"
    with pytest.raises(ModeError):
        mm.get_mode("M99")


def test_validacion_de_entradas_y_estados():
    assert mm.validate_inputs("M01", {"question_set": [{"id": "a"}], "corpus_refs": ["x"]}) == []
    assert len(mm.validate_inputs("M03", {"brief_ref": "", "acceptance": []})) == 3
    assert mm.validate_inputs("M10", "no es un mapa")
    t = ModeTracker("M03")
    with pytest.raises(ModeError, match="transición"):
        t.go("closed")
    with pytest.raises(ModeError, match="desconocido"):
        t.go("volando")
    assert mm.validate_output("M10", {"findings": []}) == ["falta «cannot_verify» en la salida", "falta «lens_errors» en la salida"]


# ── M01 ─────────────────────────────────────────────────────────────────────
M01_IN = {"question_set": [{"id": "q1", "question": "¿módulo auth?"}, {"id": "q2", "question": "¿módulo cache?"}, {"id": "q3", "question": "¿módulo db?"}],
          "corpus_refs": ["auth.md", "cache.md", "db.md"]}


async def test_m01_conserva_la_contradiccion_y_no_vota():
    async def inv(q, refs):
        return {"claims": {"q1": [{"topic": "timeout", "text": "el timeout es 30 s", "source_ref": "auth.md", "value": "30"}],
                           "q2": [{"topic": "timeout", "text": "el timeout es 5 s", "source_ref": "cache.md", "value": "5"}],
                           "q3": [{"topic": "timeout", "text": "el timeout es 5 s", "source_ref": "db.md", "value": "5"}]}[
            {"¿módulo auth?": "q1", "¿módulo cache?": "q2", "¿módulo db?": "q3"}[q]]}
    r = await mm.run_research(M01_IN, researcher=inv)
    assert r["status"] == "complete" and len(r["contradictions"]) == 1                    # 2 contra 1 NO decide
    con = r["contradictions"][0]
    assert con["topic"] == "timeout" and {c["value"] for c in con["claims"]} == {"30", "5"} and all(c["contested"] for c in con["claims"])
    assert r["trail"] == ["start", "researching", "synthesizing", "complete"]


async def test_m01_fuente_caida_entrega_parcial_con_lagunas_y_exige_cita():
    async def inv(q, refs):
        if "cache" in q:
            raise SourceUnavailable("cache.md no responde")
        if "db" in q:
            raise RuntimeError("secreto-interno")
        return {"claims": [{"topic": "a", "text": "con cita", "source_ref": "auth.md"}, {"topic": "b", "text": "inventada", "source_ref": "http://otra"}]}
    r = await mm.run_research(M01_IN, researcher=inv)
    assert r["status"] == "partial" and [g["qid"] for g in r["gaps"]] == ["q2", "q3"]
    assert "secreto-interno" not in str(r["gaps"]) and "RuntimeError" in r["gaps"][1]["reason"]
    assert [c["text"] for c in r["answers"][0]["claims"]] == ["con cita"] and r["rejected_claims"][0]["reason"] == "sin cita dentro del corpus"

    async def todo_caido(q, refs):
        raise SourceUnavailable("x")
    assert (await mm.run_research(M01_IN, researcher=todo_caido))["status"] == "failed"


async def test_m01_entradas_invalidas_y_pizarra(tmp_path):
    with pytest.raises(ModeError):
        await mm.run_research({"question_set": [{"id": "a", "question": "q"}, {"id": "a", "question": "r"}], "corpus_refs": ["x"]}, researcher=None)
    with pytest.raises(ModeError):
        await mm.run_research({"corpus_refs": ["x"]}, researcher=None)
    bb = Blackboard(tmp_path / "b.db")

    async def inv(q, refs):
        v = {"¿módulo auth?": "1", "¿módulo cache?": "2", "¿módulo db?": "1"}[q]
        return {"claims": [{"topic": "t", "text": f"valor {v}", "source_ref": refs[0], "value": v}]}

    async def ver(c):
        return "verified" if c["value"] == "1" else "cannot_verify"
    r = await mm.run_research(M01_IN, researcher=inv, verifier=ver, board=bb, snapshot="s1")
    ids = [c["board_id"] for a in r["answers"] for c in a["claims"]]
    assert r["board_errors"] == [] and {bb.get(i)["status"] for i in ids} == {"disputed"}   # la contradicción deja todo disputed
    bb.close()


# ── M03 ─────────────────────────────────────────────────────────────────────
M03_IN = {"brief_ref": "docs/brief.md", "baseline_sha": "abc123", "acceptance": ["valida el email", "sin dependencias nuevas"]}


class Guion:
    def __init__(self, *resp):
        self.resp, self.vistos = list(resp), []

    async def __call__(self, *a):
        self.vistos.append(a)
        return self.resp.pop(0) if len(self.resp) > 1 else self.resp[0]


def aprobar():
    return {"verdict": "approve", "issues": []}


def cambios(*issues):
    return {"verdict": "changes", "issues": [{"id": i, "text": f"problema {i}"} for i in issues]}


def tests_ok():
    return {"ok": True, "detail": "12 passed"}


async def test_m03_detecta_requisito_omitido_y_codigo_innecesario_y_cierra_al_corregir():
    impl = Guion({"diff": "v1", "explanation": "todo perfecto"}, {"diff": "v2", "explanation": "arreglado"})
    spec = Guion(cambios("req-email"), aprobar())
    cal = Guion(cambios("codigo-innecesario"), aprobar())
    r = await mm.run_sequential_review(M03_IN, implementer=impl, tests=Guion(tests_ok()), spec_reviewer=spec, quality_reviewer=cal)
    assert r["state"] == "closed" and r["corrections_used"] == 1 and r["verdicts"] == {"spec": "approve", "quality": "approve"}
    assert [h["issues"] for h in r["history"]] == [["req-email", "codigo-innecesario"], []]
    assert {i["id"] for i in impl.vistos[1][2]} == {"req-email", "codigo-innecesario"}      # la corrección recibe los problemas de AMBOS revisores
    paquete = spec.vistos[0][0]
    assert paquete["diff"] == "v1" and paquete["tests"]["ok"] and paquete["acceptance"] == M03_IN["acceptance"]
    assert paquete["producer_explanation"].startswith("[DATO del productor")                # la explicación no es la evidencia


async def test_m03_maximo_dos_correcciones_luego_bloqueado_con_evidencia():
    n = {"i": 0}

    async def impl(brief, acc, fb):
        n["i"] += 1
        return {"diff": f"v{n['i']}", "explanation": "ya está"}
    r = await mm.run_sequential_review(M03_IN, implementer=impl, tests=Guion(tests_ok()), spec_reviewer=Guion(cambios("req-email")),
                                       quality_reviewer=Guion(aprobar()))
    assert r["state"] == "blocked" and r["corrections_used"] == 2 and n["i"] == 3         # 1 intento + 2 correcciones, ni una más
    assert r["unresolved"][0]["id"] == "req-email" and "agotadas" in r["reason"]           # nada se esconde al agotar el tope
    assert r["trail"][-1] == "blocked"


async def test_m03_sin_progreso_y_excepcion_humana():
    impl = Guion({"diff": "igual", "explanation": "x"})
    r = await mm.run_sequential_review(M03_IN, implementer=impl, tests=Guion(tests_ok()), spec_reviewer=Guion(cambios("a")), quality_reviewer=Guion(aprobar()))
    assert r["state"] == "blocked" and "sin progreso" in r["reason"] and r["corrections_used"] == 1
    for mala in ({"by": "agent", "via": "ui", "issue_ids": ["a"]}, {"by": "human", "via": "tool", "issue_ids": ["a"]}, {"by": "human", "via": "ui", "issue_ids": []}):
        r = await mm.run_sequential_review(M03_IN, implementer=Guion({"diff": "igual"}), tests=Guion(tests_ok()), spec_reviewer=Guion(cambios("a")),
                                           quality_reviewer=Guion(aprobar()), human_exception=mala)
        assert r["state"] == "blocked"
    ok = await mm.run_sequential_review(M03_IN, implementer=Guion({"diff": "igual"}), tests=Guion(tests_ok()), spec_reviewer=Guion(cambios("a")),
                                        quality_reviewer=Guion(aprobar()), human_exception={"by": "human", "via": "ui", "issue_ids": ["a"]})
    assert ok["state"] == "closed_with_exception" and ok["exception"]["issue_ids"] == ["a"] and ok["unresolved"]


async def test_m03_pruebas_rojas_no_se_exceptuan_ni_se_cierra_con_cannot_verify():
    exc = {"by": "human", "via": "ui", "issue_ids": ["tests-red"]}
    r = await mm.run_sequential_review(M03_IN, implementer=Guion({"diff": "igual"}), tests=Guion({"ok": False, "detail": "1 failed"}),
                                       spec_reviewer=Guion(aprobar()), quality_reviewer=Guion(aprobar()), human_exception=exc)
    assert r["state"] == "blocked" and r["unresolved"][0]["id"] == "tests-red"
    r = await mm.run_sequential_review(M03_IN, implementer=Guion({"diff": "d"}), tests=Guion(tests_ok()),
                                       spec_reviewer=Guion({"verdict": "cannot_verify"}), quality_reviewer=Guion(aprobar()))
    assert r["state"] == "blocked" and "no puede verificar" in r["reason"] and r["corrections_used"] == 0


async def test_m03_validaciones():
    uno = Guion(aprobar())
    with pytest.raises(ModeError, match="distintos"):
        await mm.run_sequential_review(M03_IN, implementer=Guion({"diff": "d"}), tests=Guion(tests_ok()), spec_reviewer=uno, quality_reviewer=uno)
    with pytest.raises(ModeError, match="sin diff|no entregó"):
        await mm.run_sequential_review(M03_IN, implementer=Guion({"diff": " ", "explanation": "solo palabras"}), tests=Guion(tests_ok()),
                                       spec_reviewer=Guion(aprobar()), quality_reviewer=Guion(aprobar()))
    with pytest.raises(ModeError, match="sin indicar"):
        await mm.run_sequential_review(M03_IN, implementer=Guion({"diff": "d"}), tests=Guion(tests_ok()),
                                       spec_reviewer=Guion({"verdict": "changes", "issues": []}), quality_reviewer=Guion(aprobar()))
    with pytest.raises(ModeError):
        await mm.run_sequential_review({"brief_ref": "x"}, implementer=None, tests=None, spec_reviewer=None, quality_reviewer=None)
    with pytest.raises(ModeError, match="evidencia de pruebas"):
        mm.build_review_packet(M03_IN, {"diff": "d"}, None)


# ── M10 ─────────────────────────────────────────────────────────────────────
M10_IN = {"diff_ref": "pr/12", "base": "aaa", "head": "bbb", "risk_map": {"seguridad": ["api/auth.py"], "rendimiento": ["api/auth.py", "api/db.py"],
                                                                         "pruebas": ["tests/t.py"]}}


async def test_m10_dos_lentes_mismo_defecto_un_hallazgo_con_dos_evidencias():
    async def seg(lens, files, *a):
        return [{"file": "./api/auth.py", "symbol": "login", "defect": "SQL injection", "severity": "high", "evidence": "concatena la entrada", "test": "t_sqli"}]

    async def rend(lens, files, *a):
        return [{"file": "api/auth.py", "symbol": "login", "defect": "sql-injection", "severity": "critical", "evidence": "consulta construida con f-string"},
                {"file": "api/db.py", "symbol": "q", "defect": "n+1", "severity": "low", "evidence": "bucle de consultas"}]

    async def pru(lens, files, *a):
        return []
    r = await mm.run_lens_review(M10_IN, lens_reviewers={"seguridad": seg, "rendimiento": rend, "pruebas": pru})
    assert len(r["findings"]) == 2
    f = r["findings"][0]
    assert f["file"] == "api/auth.py" and f["lenses"] == ["seguridad", "rendimiento"] and len(f["evidences"]) == 2
    assert f["severity"] == "critical" and f["test"] == "t_sqli" and r["findings"][1]["defect"] == "n-1"
    assert r["trail"][-1] == "done" and r["cannot_verify"] == [] and r["lens_errors"] == {}


async def test_m10_info_insuficiente_es_cannot_verify_y_lentes_rotas_no_tumban_todo():
    async def vago(lens, files, *a):
        return [{"description": "algo huele mal"}, {"file": "a.py", "defect": "x", "evidence": ""}, "basura"]

    async def roto(lens, files, *a):
        raise RuntimeError("modelo caído")

    async def bueno(lens, files, *a):
        return [{"file": "a.py", "symbol": "f", "defect": "x", "evidence": "visto", "severity": "inventada"}]
    r = await mm.run_lens_review(M10_IN, lens_reviewers={"seguridad": vago, "rendimiento": roto, "pruebas": bueno})
    assert len(r["cannot_verify"]) == 2 and all("información insuficiente" in c["why"] for c in r["cannot_verify"])
    assert r["lens_errors"] == {"rendimiento": "error del revisor: RuntimeError"} and r["findings"][0]["severity"] == "low"
    todo = await mm.run_lens_review(M10_IN, lens_reviewers={})
    assert todo["findings"] == [] and len(todo["lens_errors"]) == 3 and todo["trail"][-1] == "failed"


async def test_m10_verificador_y_orden_y_cada_lente_solo_ve_lo_suyo():
    vistos = {}

    async def rev(lens, files, *a):
        vistos[lens] = files
        return [{"file": f"{lens}.py", "defect": "d", "evidence": "e", "severity": "medium" if lens != "pruebas" else "high"}]

    async def ver(f):
        return {"seguridad.py": "rejected", "rendimiento.py": "cannot_verify"}.get(f["file"], "confirmed")
    r = await mm.run_lens_review(M10_IN, lens_reviewers={k: rev for k in M10_IN["risk_map"]}, verifier=ver)
    assert vistos == M10_IN["risk_map"]
    assert [f["file"] for f in r["findings"]] == ["pruebas.py"] and r["findings"][0]["verified"]
    assert [c["file"] for c in r["cannot_verify"]] == ["rendimiento.py"]
    with pytest.raises(ModeError):
        await mm.run_lens_review({**M10_IN, "risk_map": {"x": []}}, lens_reviewers={})
