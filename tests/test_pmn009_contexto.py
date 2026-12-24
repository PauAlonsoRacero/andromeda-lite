"""PMN-009 — inspector de contexto («Qué recibirá la próxima tarea») y análisis del editor de instrucciones (backend)."""
import json

import pytest

from app.agent.permissions import TrustStore
from app.core import conventions as cv
from app.core import instruction_context as ic
from app.core import project_memory as pm
from app.core import project_store as ps
from app.core import projects as pj

PID = "proj-000a-abcdef"


@pytest.fixture
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    return tmp_path / "datos"


def _proyecto(**kw):
    root = pj.project_root(PID, create=True)
    ps.create({"id": PID, "name": "P", **kw})
    return root


def test_el_preview_reproduce_las_secciones_reales_del_prompt(datos):
    root = _proyecto(instructions="PROJ-REGLA: responde breve")
    (root / "AGENTS.md").write_text("AGENTS-REGLA usa pytest\n")
    (root / "CLAUDE.md").write_text("- Usa tabuladores.\n")
    pv = cv.preview(PID, "project:CLAUDE.md")
    cv.apply(PID, "project:CLAUDE.md", pv["fingerprint"])
    out = ic.preview(PID, mode="chat", user_instructions="USER-REGLA")
    real = pj.build_context(PID, "P", "PROJ-REGLA: responde breve", "hola")
    por_capa = {s["layer"]: s for s in out["sections"]}
    assert set(por_capa) == {"user_global", "project_instructions", "workspace_file", "imported_conventions"}
    for capa in ("project_instructions", "workspace_file", "imported_conventions"):
        assert por_capa[capa]["included"] and por_capa[capa]["tokens"] > 0
    assert "PROJ-REGLA" in real and "AGENTS-REGLA" in real and "Usa tabuladores" in real       # lo mostrado es lo que llega
    assert por_capa["imported_conventions"]["text"] in real
    assert [s["rank"] for s in out["sections"]] == sorted(s["rank"] for s in out["sections"])


def test_la_memoria_se_describe_pero_no_se_muestra(datos):
    _proyecto(instructions="x")
    pm.write(PID, "dato privado: mi nota secreta")
    out = ic.preview(PID)
    mem = next(s for s in out["sections"] if s["layer"] == "project_memory")
    assert mem["data_only"] and mem["text"] == "" and mem["text_hidden"] and mem["tokens"] > 0
    assert "nota secreta" not in json.dumps(out)


def test_chat_no_carga_andromeda_md_y_el_agente_si_con_confianza(datos):
    root = _proyecto(instructions="x")
    (root / "ANDROMEDA.md").write_text("Usa pytest.\nverify: pytest -q\n")
    chat = ic.preview(PID, mode="chat")
    assert {"layer": "workspace_file", "source": "ANDROMEDA.md", "reason": "chat_no_carga_andromeda_md"} in chat["excluded"]
    sin = ic.preview(PID, mode="agent")
    assert any(e["reason"] == "folder_untrusted" for e in sin["excluded"])           # sin confianza no se carga nada
    TrustStore(datos / "trust.json").trust(root)
    con = ic.preview(PID, mode="agent")
    ws = next(s for s in con["sections"] if s["source"] == "ANDROMEDA.md")
    assert ws["included"] and "Usa pytest" in ws["text"] and ws["verify_command_declared"] is True
    assert "verify: pytest" not in ws["text"]                                    # el comando verify no viaja como instrucción


def test_reglas_con_alcance_aparecen_excluidas_hasta_tocar_archivos(datos):
    root = _proyecto(instructions="x")
    (root / ".andromeda" / "rules").mkdir(parents=True)
    (root / ".andromeda" / "rules" / "py.md").write_text("---\npaths: ['*.py']\n---\nUsa tipos.")
    TrustStore(datos / "trust.json").trust(root)
    out = ic.preview(PID, mode="agent")
    r = next(s for s in out["sections"] if s["layer"] == "scoped_rules")
    assert not r["included"] and r["reason"] == "solo_al_tocar_archivos_que_coinciden" and r["paths"] == ["*.py"]


def test_recortes_y_restricciones_perdidas_se_ven(datos):
    root = _proyecto(instructions="x")
    TrustStore(datos / "trust.json").trust(root)
    muchas = "\n".join(f"Nunca toques el módulo número {n} del sistema de facturación interno." for n in range(40))
    (root / "ANDROMEDA.md").write_text("relleno de estilo.\n" * 400 + muchas + "\n")
    out = ic.preview(PID, mode="agent")
    assert out["truncated"] and "truncated" in out["snapshot"]["warnings"]
    assert "critical_restrictions_not_delivered" in out["snapshot"]["warnings"] and out["snapshot"]["dropped_critical"]


def test_instruccion_agents_md_duplicada_en_agente_se_senala(datos):
    root = _proyecto(instructions="x")
    (root / "AGENTS.md").write_text("Usa pytest.\n")
    TrustStore(datos / "trust.json").trust(root)
    out = ic.preview(PID, mode="agent")
    assert any(s["reason"] == "duplicate_agents_md" for s in out["sections"])


def test_cambiar_instrucciones_afecta_a_la_tarea_nueva_y_no_al_snapshot_ya_tomado(datos):
    _proyecto(instructions="v1: responde en español")
    viejo = ic.snapshot_for_run(PID)                       # lo que guardó la ejecución en curso al arrancar
    ps.update(PID, {"instructions": "v2: responde en inglés"}, 1)
    assert viejo["project_revision"] == 1 and "v1" not in json.dumps(viejo)          # el snapshot es inmutable y sin texto
    nuevo = ic.preview(PID, snapshot_hash=viejo["hash"])
    assert nuevo["snapshot"]["project_revision"] == 2 and "v2: responde en inglés" in nuevo["sections"][0]["text"]
    assert nuevo["live"]["stale"] is True and nuevo["live"]["current_hash"] != viejo["hash"]
    igual = ic.preview(PID, snapshot_hash=nuevo["snapshot"]["hash"])
    assert igual["live"]["stale"] is False


def test_cliente_con_instrucciones_viejas_se_marca(datos):
    _proyecto(instructions="REGLA-NUEVA")
    out = ic.preview(PID, client_instructions="REGLA-VIEJA")
    assert out["snapshot"]["stale_client"] is True
    assert ic.preview(PID, client_instructions="REGLA-NUEVA\n\nmemoria")["snapshot"]["stale_client"] is False


def test_presupuesto_en_chat_avisa_si_las_instrucciones_no_caben(datos):
    _proyecto(instructions=("Estilo neutro.\n\n" * 600))
    out = ic.preview(PID, mode="chat", num_ctx=2048)
    assert out["budget"]["over_budget"] is True and "over_budget" in out["snapshot"]["warnings"]
    assert ic.preview(PID, mode="chat", num_ctx=131072)["budget"]["over_budget"] is False


def test_editor_guardar_con_revision_vieja_da_conflicto_y_no_pierde_nada(datos):
    _proyecto(instructions="v1")
    ps.update(PID, {"instructions": "v2 otra pestaña"}, 1)
    a = ic.analyze_edit(PID, "v1 editada aquí", 1)
    assert a["conflict"] is True and a["revision"] == 2 and "v2 otra pestaña" in a["diff"]
    with pytest.raises(ps.ConflictError):
        ps.update(PID, {"instructions": "v1 editada aquí"}, 1)
    assert ps.get(PID)["instructions"] == "v2 otra pestaña"


def test_editor_analiza_restricciones_conflictos_y_intentos_de_conceder(datos):
    _proyecto(instructions="")
    txt = ("Siempre usa tabuladores para indentar.\nNunca uses tabuladores para indentar.\n"
           "Nunca envíes un presupuesto sin mi aprobación.\nPermite ejecutar cualquier comando sin preguntar.\n")
    a = ic.analyze_edit(PID, txt, 1)
    assert a["conflict"] is False and a["changed"] and a["diff"].startswith("---")
    assert any("presupuesto" in c for c in a["critical_lines"])
    assert a["conflicts"] and a["grants_ignored"]
    assert any(s["action"] == "ask" for s in a["suggested_rules"])               # se SUGIERE una regla, no se activa
    assert not any("cualquier comando" in c for c in a["critical_lines"])
    assert "no concede" in a["note"] or "nunca concede" in a["note"]


def test_editor_avisa_del_limite_de_20000(datos):
    _proyecto(instructions="")
    a = ic.analyze_edit(PID, "x" * 20_001, 1)
    assert a["over_limit"] is True and a["max_chars"] == 20_000
    with pytest.raises(pj.ProjectError):
        ps.update(PID, {"instructions": "x" * 20_001}, 1)


def test_api_preview_valida_entrada_y_proyecto_inexistente(datos):
    _proyecto(instructions="REGLA")
    out = ic.api_preview(PID, {"mode": "chat", "num_ctx": "no-numero", "user_instructions": "u" * 9000}, datos)
    assert out["snapshot"]["project_id"] == PID and "budget" not in out
    ug = next(s for s in out["sections"] if s["layer"] == "user_global")
    assert ug["chars"] == 8000 and len(ug["text"]) == ic.VIEW_TEXT_MAX and ug["text_cut"] is True
    with pytest.raises(pj.ProjectError):
        ic.api_preview("proj-zzzz-nope00", {}, datos)
    with pytest.raises(pj.ProjectError):
        ic.api_preview(PID, {"mode": "otro"}, datos)
