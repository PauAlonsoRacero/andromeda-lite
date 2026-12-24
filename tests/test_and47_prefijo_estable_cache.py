"""AND-47 — prefijo estable con dos preguntas, invalidación por versión/política y métrica cached/uncached/unknown."""
from app.core import prefix_telemetry as pt
from app.core.prompt_builder import PromptParts


def _parts(msg, version=None):
    p = PromptParts()
    p.notice, p.style, p.skill = "Eres Andromeda.", "Sé conciso.", "skill X"
    p.history = "Usuario: hola\nAsistente: buenas"
    p.message = msg
    if version:
        p.meta["policy_version"] = version
    return p


def test_serializacion_identica_con_dos_preguntas_sobre_el_prompt_real():
    a, b = _parts("¿Qué hora es?").render(), _parts("Explícame git rebase").render()
    cuerpo = lambda s: s.rsplit("\n\n---\n\n", 1)[0]          # noqa: E731
    assert cuerpo(a).encode() == cuerpo(b).encode()
    assert not pt.volatile_in(cuerpo(a))


def test_cambio_de_version_o_politica_invalida_y_no_es_evitable():
    pt.invalidate()
    base = {"sistema": "S", "historial": "H", "mensaje": "m"}
    pt.observe("c1", base, version=pt.version_tag("p1"))
    ok = pt.observe("c1", {**base, "mensaje": "otra"}, version=pt.version_tag("p1"))
    assert ok["primer_corte"] is None
    r = pt.observe("c1", base, version=pt.version_tag("p2"))
    assert r["primer_corte"] == "version" and r["evitable"] is False


def test_sin_version_comportamiento_anterior():
    pt.invalidate()
    pt.observe("c2", {"sistema": "S"})
    assert pt.observe("c2", {"sistema": "S2"})["evitable"] is True


def test_invalidate_explicito():
    pt.observe("c3", {"sistema": "S"})
    assert pt.invalidate("c3") == 1
    assert pt.observe("c3", {"sistema": "otro"})["primer_corte"] is None


def test_cache_status_tri_valor_sin_inventar():
    assert pt.cache_status(1000, 1000) == "unknown"                                   # Ollama cuenta todo: no fiable
    assert pt.cache_status(1000, None, count_excludes_cached=True) == "unknown"
    assert pt.cache_status(0, 10, count_excludes_cached=True) == "unknown"
    assert pt.cache_status(1000, 100, count_excludes_cached=True) == "cached"
    assert pt.cache_status(1000, 980, count_excludes_cached=True) == "uncached"
    assert pt.cache_status(1000, 800, count_excludes_cached=True) == "unknown"        # zona gris
    assert any("prefix_cache_total" in l and 'estado="unknown"' in l for l in pt.prometheus_lines())
