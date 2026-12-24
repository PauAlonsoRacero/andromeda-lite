"""La memoria no se contradice: la última orden de idioma sustituye a las anteriores; la negación no es un duplicado."""
import asyncio

from app.memory import ranking as rk
from app.memory.consolidate import canonical, consolidate_data, lang_statement
from app.memory.profile import MemoryProfile


def test_lang_statement():
    assert lang_statement("Prefiero que me hables en castellano") == ("pos", "español")
    assert lang_statement("I prefer to talk in english") == ("pos", "inglés")
    assert lang_statement("prefiero no hablar en inglés") == ("neg", "inglés")
    assert lang_statement("I do not prefer to talk in english") == ("neg", "inglés")
    assert lang_statement("Me gusta el alemán") is None and lang_statement("ME GUSTA EL INGLÉS") is None
    assert canonical("pos", "español") == "Prefiere que le hablen en español"


def test_la_negacion_no_es_duplicado():
    vecinos = [{"id": "a", "content": "Prefiero hablar en inglés"}]
    assert rk.decide_op("prefiero no hablar en inglés", vecinos) == ("update", "a")
    assert rk.decide_op("Prefiero hablar en inglés", vecinos)[0] == "duplicate"


def test_perfil_ultima_orden_gana(tmp_path):
    p = MemoryProfile(tmp_path / "p.json")
    p.upsert_fact("nota:a", "Prefiero hablar en inglés")
    p.upsert_fact("nota:b", "ME GUSTA EL INGLÉS")
    p.upsert_fact("idioma", "Prefiero que me hables en castellano")
    facts = p.get()["facts"]
    assert [v for v in facts.values() if lang_statement(v)] == ["Prefiere que le hablen en español"]
    assert any("gusta el inglés" in v.lower() for v in facts.values())


def test_migracion_de_un_perfil_viejo():
    data = {"facts": {"x": "Prefiero hablar en inglés.", "idioma": "Prefiero que me hables en castellano.", "g": "ME GUSTA EL INGLÉS."},
            "meta": {"x": 1, "idioma": 5, "g": 2}, "manual": "I prefer to talk in english"}
    assert consolidate_data(data)
    assert "x" not in data["facts"] and "idioma" in data["facts"]
    assert data["facts"]["g"] == "Me gusta el inglés."


def test_texto_manual_viejo_no_se_impone(tmp_path):
    p = MemoryProfile(tmp_path / "p.json")
    p.set_manual("I prefer to talk in english\nTrabajo en Aritex")
    p.upsert_fact("idioma", "Prefiero que me hables en castellano")
    r = p.render()
    assert "Aritex" in r and "english" not in r and "español" in r


def test_almacen_semantico_sustituye_la_orden_vieja(tmp_path):
    from app.memory.store import SemanticMemoryStore
    s = SemanticMemoryStore(str(tmp_path / "m.db"), "http://127.0.0.1:9")

    async def go():
        await s.add_fact("Prefiero hablar en inglés", decide=False)
        await s.add_fact("prefiero no hablar en inglés", decide=False)
        await s.add_fact("Prefiero que me hables en castellano", decide=False)
        return [r["content"] for r in await s.list_all()]
    out = asyncio.run(go())
    assert [c for c in out if lang_statement(c)] == ["Prefiere que le hablen en español"]
