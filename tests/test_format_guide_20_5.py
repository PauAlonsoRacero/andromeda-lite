from app.core.styles import FORMAT_GUIDE, style_directive


def test_apagada_por_defecto_no_cambia_nada(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_FORMAT_GUIDE", raising=False)
    assert style_directive("normal") == "" and "Formatting:" not in style_directive("concise")


def test_activada_se_anade_a_cualquier_estilo(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_FORMAT_GUIDE", "1")
    assert style_directive("normal") == FORMAT_GUIDE
    d = style_directive("concise")
    assert d.startswith("Response style: concise") and d.endswith(FORMAT_GUIDE)
    assert len(FORMAT_GUIDE.split()) < 60            # pauta corta: coste fijo pequeño
