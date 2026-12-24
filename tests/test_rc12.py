from app.agent.lint import lint_html, web_language


def test_output_language():
    assert web_language("Crea una página en inglés", "es") == "en"
    assert web_language("Build a site in Spanish", "en") == "es"
    assert web_language("Crea una página web para una librería", "en") == "es"
    assert web_language("HTML", "ca") == "ca"


def test_html_repair():
    warnings = " ".join(lint_html('<html>\n<a href="#">Todo: 12</a></html>', None))
    assert "Líneas 2" in warnings and "relleno" not in warnings
    assert "relleno" in " ".join(lint_html("TODO: introducir nombre", None))


def test_web_notices():
    menu = '<nav><button>Comprar</button></nav>'
    hidden = '<style>nav { display:none }</style>'
    fixed = '<style>header{position:fixed}</style>'
    assert 'oculto' in ' '.join(lint_html(hidden + menu, None))
    assert '360px' in ' '.join(lint_html(fixed + menu, None))
    assert '360px' not in ' '.join(lint_html(fixed + '<style>nav{flex-wrap:wrap}</style>' + menu, None))
    src = '<script>const item={autor:"Ana"};const label=`${item.author}`</script>'
    assert 'undefined' in ' '.join(lint_html(src, None))


def test_named_plugin_requires_whole_word():
    from app.capabilities.install_suggest import MIN_SCORE, Candidate, score

    candidate = Candidate("plugin", "context7", "Context7", names=("context7",))
    assert score("Resume el contexto y guarda un informe", candidate)[0] < MIN_SCORE
    assert score("Usa Context7", candidate)[1]["named"] == "context7"


def test_filter_identifier():
    src = '<script>cards.forEach(cardItem => {cardIten.setAttribute("hidden",true)})</script>'
    assert 'cardIten' in ' '.join(lint_html(src, None))
    assert 'bucle' not in ' '.join(lint_html(src.replace('cardIten', 'cardItem'), None))


def test_pdf_nonbreaking_hyphen(tmp_path):
    from app.artifacts.export_fidelity import extract_text
    from app.core.docgen.render import render_pdf

    out = tmp_path / "rango.pdf"
    spec = {"title": "Rango 2‑4", "blocks": [{"type": "paragraph", "text": "Entre 2‑4 °C."}]}
    render_pdf(spec, out)
    assert extract_text("pdf", out.read_bytes()).count("2‑4") == 2
