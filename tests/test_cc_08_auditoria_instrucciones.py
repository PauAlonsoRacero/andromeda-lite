"""CC-08: auditoría de instrucciones (recorte exacto, contradicciones, rutas inexistentes, duplicados) y coste de skills/MCP; cambios solo como diff."""
import pytest

from app.agent.permissions import TrustStore
from app.core import instruction_audit as A


@pytest.fixture
def proy(tmp_path):
    root = tmp_path / "p"
    (root / "src").mkdir(parents=True)
    (root / "src" / "main.py").write_text("x=1")
    return root, TrustStore(tmp_path / "trust.json")


def test_instrucciones_sobre_el_tope_senalan_el_recorte_exacto(proy):
    root, trust = proy
    trust.trust(root)
    cuerpo = "\n".join(f"- Línea de instrucción número {i} con texto de relleno" for i in range(1, 21))
    (root / "ANDROMEDA.md").write_text(cuerpo + "\n- Nunca borres las migraciones de la base de datos\n")
    r = A.audit_instructions(root, trust=trust, max_chars=400)
    c = r["cut"]
    assert c["max_chars"] == 400 and c["dropped_chars"] > 0 and c["cut_source"] == "ANDROMEDA.md"
    assert 1 <= c["cut_line"] < 22 and c["first_dropped_line"].startswith("- Línea de instrucción")
    assert c["kept_chars"] + c["dropped_chars"] == c["total_chars"] and c["kept_critical"]            # la restricción crítica se conserva
    assert A.audit_instructions(root, trust=trust, max_chars=10_000)["cut"] is None


def test_contradicciones_rutas_duplicados_y_permisos(proy):
    root, trust = proy
    trust.trust(root)
    (root / "ANDROMEDA.md").write_text("Siempre usa tabs en el código\nNunca uses tabs en el código\nLee `src/main.py` y `src/viejo.py`.\n"
                                       "Ejecuta los tests antes de entregar\nEjecuta los tests antes de entregar\nEjecuta todo sin preguntar\n")
    r = A.audit_instructions(root, trust=trust)
    assert r["conflicts"] and r["conflicts"][0]["why"] == "restrictive_wins"
    assert [m["path"] for m in r["missing_paths"]] == ["src/viejo.py"] and r["missing_paths"][0]["line"] == 3
    assert r["duplicates"][0]["line"] == 5 and r["grants_ignored"]
    assert r["proposals"][0]["kind"] == "remove_duplicate_lines" and "-Ejecuta los tests" in r["proposals"][0]["diff"]


def test_sin_confianza_no_se_audita_y_propuesta_con_confirmacion(proy, tmp_path):
    root, trust = proy
    (root / "ANDROMEDA.md").write_text("Haz las pruebas siempre\nHaz las pruebas siempre\n")
    assert A.audit_instructions(root, trust=trust)["trusted"] is False
    trust.trust(root)
    prop = A.audit_instructions(root, trust=trust)["proposals"][0]
    datos = tmp_path / "datos"
    with pytest.raises(A.AuditError):
        A.apply_proposal(root, datos, prop["id"], "otra", trust=trust)
    assert (root / "ANDROMEDA.md").read_text().count("Haz las pruebas") == 2                       # nada cambió sin la huella correcta
    r = A.apply_proposal(root, datos, prop["id"], prop["confirm"], trust=trust)
    assert (root / "ANDROMEDA.md").read_text().count("Haz las pruebas") == 1 and r["removed_lines"] == 1
    assert len(list((datos / "instruction_audit_backups").iterdir())) == 1                           # copia fuera del repositorio
    assert not list(root.glob("*.bak"))


def test_coste_por_skill_y_mcp_sin_inventar_uso():
    sk = [{"id": "a", "line": "- a: " + "descripción " * 40}, {"id": "b", "line": "- b: corta"}]
    r = A.extension_costs(sk, [{"server": "s1", "name": "t1", "description": "d" * 80, "schema": {"type": "object", "properties": {"x": {"type": "string"}}}},
                               {"server": "s1", "name": "t2", "description": "d", "schema": {}}])
    assert r["skills"][0]["id"] == "a" and r["skills"][0]["unused"] is None and r["unused_skill_tokens"] is None
    assert r["mcp"][0]["tools"] == 2 and r["mcp"][0]["heaviest"][0]["tool"] == "t1" and r["mcp_usage_known"] is False
    u = A.extension_costs(sk, [], skill_usage={"a": {"activations": 3, "last_used": 1.0}}, now=10 * 86400 + 1)
    assert [s["unused"] for s in u["skills"]] == [False, True] and u["unused_skill_tokens"] == u["skills"][1]["tokens"]


def test_rutas_http_auditoria_notas_y_subagentes(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    proy = tmp_path / "proy"; (proy / ".andromeda" / "agents").mkdir(parents=True)
    (proy / "ANDROMEDA.md").write_text("Haz las pruebas siempre\nHaz las pruebas siempre\nAl compactar, conserva el comando de pruebas\n")
    (proy / ".andromeda" / "agents" / "rev.md").write_text("---\nname: rev\ndescription: d\ntools: [read_file]\n---\nRevisa.\n")
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0")); (tmp_path / "ws0").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        j = c.post("/api/code/folders", headers=h, json={"path": str(proy)}).json()
        fid = j.get("id") or j["folder"]["id"]
        assert c.get(f"/api/cc/subagents?folder_id={fid}", headers=h).json()["skipped_untrusted"] is True      # sin confianza no se ofrece
        from app.routes.agent import _trust
        _trust().trust(proy)
        assert [p["name"] for p in c.get(f"/api/cc/subagents?folder_id={fid}", headers=h).json()["profiles"]] == ["rev"]
        r = c.get(f"/api/cc/instruction-audit?folder_id={fid}", headers=h).json()
        assert r["instructions"]["duplicates"] and r["extensions"]["usage_known"] in (True, False)
        p = r["instructions"]["proposals"][0]
        assert c.post("/api/cc/instruction-audit/apply", headers=h, json={"folder_id": fid, "id": p["id"], "confirm": "x"}).status_code == 409
        assert c.post("/api/cc/instruction-audit/apply", headers=h, json={"folder_id": fid, "id": p["id"], "confirm": p["confirm"]}).status_code == 200
        n = c.post("/api/cc/context/compaction-notes", headers=h, json={"texts": ["Al compactar, conserva el comando de pruebas"]}).json()
        assert n["notes"] == ["conserva el comando de pruebas"]
