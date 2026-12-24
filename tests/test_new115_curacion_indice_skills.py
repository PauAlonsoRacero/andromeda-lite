"""NEW-115 — Curación y presupuesto del índice de skills (capa ⑤).

ACEPTAR: superar el tope archiva la de menor valor, no la fijada; restaurar funciona; fusionar no pierde ejemplos de activación;
el tamaño del índice cae bajo el presupuesto. Además: las escritas a mano nunca se archivan solas, informe con qué y por qué,
archivar = mover (nada se borra) y `metadata_block(max_tokens=…)` respeta el presupuesto. Puntuación y usos simulados.
"""
import pytest

from app.skills import curation
from app.skills.curation import CurationError, Curator
from app.skills.loader import SkillRegistry, _read_origins
from app.skills.usage import UsageStore

T = 1_800_000_000.0
DIA = 86400


def _body(ejemplos, tools=("read_file", "create_document")):
    pasos = "\n".join(f"{i}. `{t}`" for i, t in enumerate(tools, 1))
    return ("## Cuándo usar\nPeticiones como:\n" + "\n".join(f"- «{e}»" for e in ejemplos) + "\n\nNo usar para:\n- «otra cosa»\n\n"
            f"## Procedimiento\n{pasos}\n\n## Errores comunes\nNinguno.\n\n## Verificación\nRevisar la salida.\n")


@pytest.fixture
def env(tmp_path):
    (tmp_path / "f").mkdir()
    reg = SkillRegistry(tmp_path / "f", tmp_path / "datos" / "user_skills")
    us = UsageStore(tmp_path / "datos" / "skill_usage.json", now=lambda: T)
    cur = Curator(tmp_path / "datos", now=lambda: T)
    return reg, us, cur


def _aprendida(reg, sid, desc, ejemplos, tools=("read_file", "create_document")):
    reg.save_user_skill(sid, sid, desc, _body(ejemplos, tools), extra_meta={"andromeda-origin": "runs"})


def _usos(us, sid, ok, fail=0, ts=T - DIA):
    runs = [{"run_id": f"{sid}-{i}", "final": "done" if i < ok else "error", "failed": [] if i < ok else [{"tool": "read_file", "error": "x"}],
             "skills": [sid], "ts": ts, "cancelled": False} for i in range(ok + fail)]
    us.ingest(runs)


# ── ACEPTAR ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_superar_el_tope_archiva_la_de_menor_valor_no_la_fijada(env):
    reg, us, cur = env
    _aprendida(reg, "ventas-mes", "Informe mensual de ventas en Word", ["informe de ventas"], ("read_file", "create_document"))
    _aprendida(reg, "facturas-pdf", "Extrae importes de facturas en PDF", ["importes de facturas"], ("read_document", "query_data"))
    _aprendida(reg, "actas-reunion", "Resume actas de reuniones del equipo", ["resume el acta"], ("read_file", "write_file"))
    _usos(us, "ventas-mes", 6)
    _usos(us, "actas-reunion", 1, fail=2)
    us.pin("facturas-pdf", True)                                             # sin usos: la de menor valor, pero fijada
    cur.set_config(max_auto=2, min_learned=0)
    rep = cur.curate(reg, us)
    assert [a["skill_id"] for a in rep["archived"]] == ["actas-reunion"]
    assert "tope de 2" in rep["archived"][0]["reason"] and rep["archived"][0]["parts"]["uses"] == 3
    assert reg.get("facturas-pdf") is not None and reg.get("ventas-mes") is not None and reg.get("actas-reunion") is None
    assert {"skill_id": "facturas-pdf", "reason": "pinned"} in rep["protected"] and rep["learned_after"] == 2
    # archivar = mover: la carpeta existe intacta en el archivo de los datos de usuario
    e = rep["archived"][0]
    assert (cur.archive_root / e["entry"] / "SKILL.md").is_file() and not (reg.user_skills_dir / "actas-reunion").exists()


def test_restaurar_funciona(env):
    reg, us, cur = env
    _aprendida(reg, "ventas-mes", "Informe mensual de ventas en Word", ["informe de ventas"])
    _aprendida(reg, "actas-reunion", "Resume actas de reuniones del equipo", ["resume el acta"], ("read_file", "write_file"))
    from app.skills.loader import _write_origin
    _write_origin(reg.user_skills_dir, "actas-reunion", {"origin": "learned", "review": "accepted"})
    _usos(us, "ventas-mes", 3)
    cur.set_config(max_auto=1, min_learned=0)
    antes = (reg.user_skills_dir / "actas-reunion" / "SKILL.md").read_text(encoding="utf-8") if reg.get("actas-reunion") else None
    e = cur.curate(reg, us)["archived"][0]
    assert e["skill_id"] == "actas-reunion" and "actas-reunion" not in _read_origins(reg.user_skills_dir)
    r = cur.restore(reg, e["entry"])
    assert r["restored"] == T and reg.get("actas-reunion") is not None
    assert (reg.user_skills_dir / "actas-reunion" / "SKILL.md").read_text(encoding="utf-8") == antes
    assert _read_origins(reg.user_skills_dir)["actas-reunion"]["origin"] == "learned"
    with pytest.raises(CurationError) as ei:
        cur.restore(reg, e["entry"])
    assert ei.value.key == "err.learn_not_found"
    e2 = cur.curate(reg, us)["archived"][0]
    _aprendida(reg, "actas-reunion", "Otra con el mismo nombre", ["otra"], ("list_dir", "find_files"))
    with pytest.raises(CurationError) as ei:
        cur.restore(reg, e2["entry"])                                      # no pisa una skill nueva con el mismo nombre
    assert ei.value.key == "err.learn_state"


def test_fusionar_no_pierde_ejemplos_de_activacion(env):
    reg, us, cur = env
    _aprendida(reg, "informe-ventas", "Informe mensual de ventas en Word", ["informe de ventas de enero", "ventas de febrero"])
    _aprendida(reg, "flujo-read-file-create-document", "Procedimiento repetido para informes", ["prepara el informe de marzo"])
    _usos(us, "informe-ventas", 4)
    rep = cur.curate(reg, us, force=True)
    assert rep["merged"] == [{"into": "informe-ventas", "from": ["flujo-read-file-create-document"], "examples_added": 1}]
    assert rep["archived"][0]["skill_id"] == "flujo-read-file-create-document" and "duplicada" in rep["archived"][0]["reason"]
    ej = curation.examples(reg.get("informe-ventas").body)
    assert ej == ["- «informe de ventas de enero»", "- «ventas de febrero»", "- «prepara el informe de marzo»"]
    assert len(reg.history("informe-ventas")) == 1                         # la fusión es una versión nueva (revertible)


def test_el_tamano_del_indice_cae_bajo_el_presupuesto(env):
    reg, us, cur = env
    temas = ["ventas", "facturas", "actas", "nominas", "pedidos", "stocks"]
    for i in range(6):
        _aprendida(reg, f"skill-{i}", f"Procedimiento aprendido de {temas[i]} " + "con detalle " * 20, [f"ejemplo {i}"],
                   (["read_file", "list_dir", "find_files", "grep_en_documentos", "query_data", "search_docs"][i], "write_file"))
        _usos(us, f"skill-{i}", i)
    cur.set_config(index_tokens=200, max_auto=10, min_learned=0)
    antes = curation.index_tokens(reg)
    assert antes > 200
    texto, omitidas = reg.metadata_block("", max_skills=50, max_tokens=200)   # en el turno ya nunca lo supera
    assert sum(-(-len(x) // 4) for x in texto.splitlines()[1:]) <= 200 and omitidas > 0
    rep = cur.curate(reg, us)
    assert rep["index_tokens_before"] == antes and rep["index_tokens_after"] <= 200 == rep["budget"]
    assert curation.index_tokens(reg) <= 200
    assert [a["skill_id"] for a in rep["archived"]] == ["skill-0", "skill-1", "skill-2", "skill-3"]   # menor valor primero
    assert all("presupuesto de 200" in a["reason"] for a in rep["archived"])


def test_escritas_a_mano_y_de_fabrica_nunca_se_archivan_solas(env, tmp_path):
    reg, us, cur = env
    (tmp_path / "f" / "de-fabrica").mkdir()
    (tmp_path / "f" / "de-fabrica" / "SKILL.md").write_text("---\nname: de-fabrica\ndescription: " + "Fábrica " * 60 + "\n---\nCuerpo.\n",
                                                            encoding="utf-8")
    reg.save_user_skill("a-mano", "a-mano", "Escrita a mano " + "detalle " * 60, "## Cuándo usar\nSiempre.\n")
    _aprendida(reg, "aprendida", "Procedimiento aprendido " + "x " * 50, ["algo"])
    cur.set_config(index_tokens=100, max_auto=1, min_learned=0)
    rep = cur.curate(reg, us)
    # lo fijo (fábrica + a mano) ya supera el presupuesto: archivar la aprendida no llegaría → no se archiva nada, se informa
    assert rep["archived"] == [] and rep["warnings"][-1]["kind"] == "over_budget_protected"
    assert reg.get("a-mano") is not None and reg.get("de-fabrica") is not None and reg.get("aprendida") is not None
    assert {"skill_id": "a-mano", "reason": "hand_written"} in rep["protected"]
    cur.set_config(index_tokens=215)                                         # alcanzable sin tocarlas: solo sale la aprendida
    rep = cur.curate(reg, us)
    assert [a["skill_id"] for a in rep["archived"]] == ["aprendida"] and reg.get("a-mano") and reg.get("de-fabrica")


def test_por_debajo_del_minimo_no_cura_y_el_plan_no_mueve_nada(env):
    reg, us, cur = env
    _aprendida(reg, "una", "Una sola aprendida", ["algo"])
    assert cur.curate(reg, us)["ran"] is False
    cur.set_config(max_auto=1, min_learned=0)
    _aprendida(reg, "otra", "Otra aprendida distinta", ["otro"], ("list_dir", "find_files"))
    plan = cur.curate(reg, us, apply=False)
    assert plan["applied"] is False and len(plan["archived"]) == 1 and reg.get("una") and reg.get("otra")
    assert cur.archive_list() == []


# ── HTTP ────────────────────────────────────────────────────────────────────────────────────────────────────────
from test_new01_skills_desde_ejecuciones import _sembrar, cliente  # noqa: E402,F401,F811


def test_rutas_http_curacion_y_restaurar(cliente):  # noqa: F811
    cl = cliente
    reg = cl.app.state.skill_registry
    _aprendida(reg, "vieja-aprendida", "Resume actas de reuniones del equipo", ["resume el acta"], ("read_file", "write_file"))
    assert cl.post("/api/skill-learning/curation", json={"max_auto": 0}).status_code == 422
    r = cl.post("/api/skill-learning/curation", json={"max_auto": 1, "min_learned": 1})
    assert r.status_code == 200 and r.json()["config"]["max_auto"] == 1 and r.json()["report"]["applied"] is False
    # aprender una segunda: al superar el tope, la aprobación cura sola y lo dice
    _sembrar(cl)
    pid = cl.post("/api/skill-learning/propose", json={"conversations": ["h0", "h1", "h2"], "consent": True,
                                                         "name": "informe-mensual"}).json()["proposals"][0]["id"]
    r = cl.post(f"/api/skill-learning/proposals/{pid}/approve", json={"approved": True})
    assert r.status_code == 200, r.text
    rep = r.json()["curation"]
    assert rep["applied"] is True and len(rep["archived"]) == 1 and rep["learned_after"] == 1
    v = cl.get("/api/skill-learning/curation").json()
    assert v["config"]["max_auto"] == 1 and len(v["archive"]) == 1 and v["plan"]["applied"] is False
    entry = v["archive"][0]["entry"]
    sid = v["archive"][0]["skill_id"]
    assert cl.get(f"/api/skills/{sid}").status_code == 404
    r = cl.post(f"/api/skill-learning/archive/{entry}/restore")
    assert r.status_code == 200 and cl.get(f"/api/skills/{sid}").status_code == 200
    assert cl.post(f"/api/skill-learning/archive/{entry}/restore").status_code == 404
