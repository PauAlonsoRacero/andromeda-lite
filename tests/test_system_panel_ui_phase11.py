"""Panel de Sistema (front): icono por tipo de equipo con punto de estado, popover, gráficos y cableado con /api/system/*."""
from _i18n import i18n_text  # VIS-11: textos en frontend/src/i18n/<idioma>.js
import pathlib
import re

SRC = pathlib.Path(__file__).resolve().parents[1] / "frontend" / "src"
rd = lambda p: (SRC / p).read_text(encoding="utf-8")


def test_la_barra_superior_usa_el_icono_de_equipo_y_no_el_boton_de_texto():
    top = rd("components/TopBar.jsx")
    assert "<SysIndicator" in top and "setShowSystem(true)" in top
    assert "top.system')}\n      </button>" not in top


def test_el_icono_cubre_todos_los_tipos_y_permite_corregirlo():
    ind = rd("components/SysIndicator.jsx")
    for k in ("laptop", "tower", "aio", "minipc", "server", "generic"):
        assert f"'{k}'" in ind
    # 13-dic (petición de Pau): el cambio de tipo de equipo sale del popover y vive en Configuración → General → Equipo.
    assert "sm-dot-" in ind and "sm.wrong" not in ind and "setChassisOverride" not in ind
    dev = rd("components/DeviceSettings.jsx")
    assert "setChassisOverride" in dev and "KINDS" in dev
    assert "/api/system/sample" in ind and "clearInterval(timer)" in ind     # solo sondea con el popover abierto


def test_el_panel_usa_el_flujo_y_lo_cierra_al_ocultarse():
    st = rd("components/SystemStatus.jsx")
    assert "openStream" in st and "visibilitychange" in st and "halt()" in st
    for ep in ("/api/system/info", "/api/system/support-info", "/api/system/processes", "/api/system/external-test"):
        assert ep in st
    assert "sm.no_sensor" in st and "InferenceHealth" in st
    for sec in ("sm.cpu", "sm.ram", "sm.gpu", "sm.io", "sm.temps", "sm.battery"):
        assert sec in st


def test_los_graficos_no_dependen_solo_del_color():
    ch = rd("components/LineChart.jsx")
    assert "stroke-dasharray" in ch and "sm-legend" in ch and "aria-label" in ch and "ArrowLeft" in ch


def test_el_velo_del_sistema_queda_bajo_la_isla_de_ventana():
    css = rd("styles/index.css")
    z = lambda sel: int(re.search(re.escape(sel) + r"\s*\{[^}]*?z-index:\s*(\d+)", css).group(1))
    assert z(".sys-overlay") < z(".tl-island")


def test_las_claves_sm_existen_en_los_seis_idiomas():
    i18n = i18n_text()
    used = set()
    for f in ("SystemStatus", "SysIndicator", "LineChart"):
        used |= set(re.findall(r"t\('(sm\.[a-z_]+)'\)", rd(f"components/{f}.jsx")))
    used |= {f"sm.kind_{k}" for k in ("laptop", "tower", "aio", "minipc", "server", "generic")}
    used |= {f"sm.alert_{c}" for c in ("swap_high", "ram_high", "vram_high", "gpu_hot", "cpu_hot", "battery_low",
                                             "memory_pressure_warn", "memory_pressure_critical")}
    for k in used:
        assert len(re.findall(r"'" + re.escape(k) + r"':", i18n)) == 6, k
