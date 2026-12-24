"""Componentes nuevos de la ronda 28/29-nov: BgCanvas (fondo WebGL2 con dithering), RichBlock (gráficos y cuestionarios bajo
demanda) y ModelClassBadge (etiqueta de clase del modelo). Comprueba el cableado; la lógica la cubren los tests de node."""
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "frontend" / "src"


def _r(p):
    return (SRC / p).read_text(encoding="utf-8")


def test_bgcanvas_sustituye_a_las_capas_css_y_cae_a_css_si_falla():
    """UI2 16-dic: el lienzo es Andromeda Field (FieldBg, carga diferida) sobre un degradado estático que queda si falla."""
    app = _r("App.jsx")
    assert "const FieldBg = lazy(() => import('./components/FieldBg.jsx'))" in app
    assert "onFail={() => setBgEngineLost(true)}" in app and 'class="a2-static"' in app
    comp = _r("components/FieldBg.jsx")
    assert "webglcontextlost" in comp and "getContext('webgl2'" in comp
    assert "app-hidden" in comp and "no-anim" in comp and "prefers-reduced-motion" in comp
    css = _r("styles/andromeda2.css")
    assert "body.theme-flat .a2-static, body.theme-flat .a2-field" in css
    assert "import './styles/andromeda2.css'" in _r("index.jsx")


def test_richblock_se_carga_bajo_demanda():
    mb = _r("components/MessageBubble.jsx")
    assert "lazy(() => import('./RichBlock.jsx'))" in mb
    assert "import ChartBlock" not in mb and "import QuizBlock" not in mb
    rb = _r("components/RichBlock.jsx")
    assert "ChartBlock" in rb and "QuizBlock" in rb


def test_model_class_badge_separado_y_reexportado():
    assert "import ModelClassBadge from './ModelClassBadge.jsx'" in _r("components/ModelExplorer.jsx")
    assert "ModelClassBadge" in _r("components/ModelReliability.jsx")
    assert "export default function ModelClassBadge" in _r("components/ModelClassBadge.jsx")
