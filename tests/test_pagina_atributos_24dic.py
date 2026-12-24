"""El validador de páginas ve los mismos atributos que el navegador."""
from app.artifacts import page_kind

def test_atributos_pegados_a_la_etiqueta_con_barra():
    assert page_kind.validate_html("<svg/onload=alert(1)>") and page_kind.validate_html('<img/src="http://x/y.png">')
    assert not page_kind.validate_html("<p>a<br/>b</p><script>const r = 4<b/2</script>")
