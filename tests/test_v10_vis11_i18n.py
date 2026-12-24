"""VIS-11 (Plan Maestro v10): un módulo de textos por idioma, cargado bajo demanda, con paridad y presupuesto de tamaño."""
import re
from pathlib import Path

import pytest

from _i18n import LANGS, locale_body

RAIZ = Path(__file__).resolve().parents[1]
FRONT = RAIZ / "frontend"
PRESUPUESTO_IDIOMA = 272 * 1024          # bytes de fuente por idioma (PMN 6-dic: 272 KiB por las claves de memoria/coordinador/escritorio; fr ~257 KiB; lo nuevo va a i18n/pmn/ bajo demanda. Antes 256: fr ~246 KB tras P5–P7 y el rediseño UI-A/B/C del 24 nov: entornos, artefactos, proyectos, memoria; antes 244, 226, 216, 208 y 200 KB)
PRESUPUESTO_INICIAL = 600 * 1024         # JS del primer pintado: index + App + un idioma (antes ~1,3 MB: index 450 KB + i18n 844 KB)


def _claves(lang):
    return re.findall(r"^\s*'([^']+)':", locale_body(lang), re.M)


def test_un_archivo_por_idioma_y_paridad_de_claves():
    base = _claves("es")
    assert len(base) > 1600 and len(set(base)) == len(base)            # sin duplicados
    for l in LANGS:
        ks = _claves(l)
        assert len(set(ks)) == len(ks), f"{l}: claves repetidas"
        assert set(ks) == set(base), f"{l}: faltan {sorted(set(base) - set(ks))[:5]} / sobran {sorted(set(ks) - set(base))[:5]}"


def test_presupuesto_por_idioma():
    for l in LANGS:
        tam = (FRONT / "src/i18n" / f"{l}.js").stat().st_size
        assert tam <= PRESUPUESTO_IDIOMA, f"{l}: {tam} B > {PRESUPUESTO_IDIOMA}"


def test_carga_bajo_demanda_y_sin_diccionario_en_el_modulo():
    src = (FRONT / "src/stores/i18n.js").read_text(encoding="utf-8")
    assert "import('../i18n/es.js')" in src and "export async function loadLang" in src
    assert not re.search(r"^\s*'[a-z0-9_.]+': ", src, re.M) and len(src) < 10_000   # el módulo ya no lleva textos
    idx = (FRONT / "src/index.jsx").read_text(encoding="utf-8")
    assert "loadLang(lang())" in idx and "import('./App.jsx')" in idx    # la app se monta con el idioma ya cargado
    assert "import App from" not in idx


def test_bundle_inicial_menor():
    dist = FRONT / "dist" / "assets"
    if not dist.exists():
        pytest.skip("sin compilar (npm run build)")
    html = (FRONT / "dist" / "index.html").read_text(encoding="utf-8")
    entrada = re.findall(r'src="/assets/([^"]+\.js)"', html)
    assert entrada, "index.html sin script de entrada"
    tam_index = sum((dist / e).stat().st_size for e in entrada)
    app = max((p for p in dist.glob("App-*.js")), key=lambda p: p.stat().st_mtime)
    idioma = max(p.stat().st_size for l in LANGS for p in dist.glob(f"{l}-*.js"))
    assert not list(dist.glob("i18n-*.js")) or all(p.stat().st_size < 50_000 for p in dist.glob("i18n-*.js"))
    assert tam_index + app.stat().st_size + idioma <= PRESUPUESTO_INICIAL, (tam_index, app.stat().st_size, idioma)


def test_sin_deteccion_de_errores_por_texto():
    malos = []
    for f in (FRONT / "src").rglob("*.jsx"):
        for n, linea in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if ("startsWith('Error')" in linea or "'Error: '" in linea) and "VIS-11" not in linea:
                malos.append(f"{f.name}:{n}")
    assert malos == []


# Textos visibles fijos en las pantallas que cita VIS-11. Permitidos: marcas, unidades y nombres técnicos.
_PERMITIDOS = {"5 min", "30 min", "Andromeda Pro", "Lite", "Pro", "VRAM", "✦ AI Platform", "Andromeda", "2 h"}


@pytest.mark.parametrize("comp", ["SettingsPanel.jsx", "ModelsPanel.jsx", "ModelExplorer.jsx", "Start.jsx"])   # BOOT-04
def test_sin_textos_fijos(comp):
    src = (FRONT / "src/components" / comp).read_text(encoding="utf-8")
    textos = [m.strip() for m in re.findall(r">([^<>{}\n]*[A-Za-zÁÉÍÓÚáéíóúñÑ]{3,}[^<>{}\n]*)<", src)]
    fijos = [x for x in textos if x and x not in _PERMITIDOS and not re.fullmatch(r"[\w.:-]+:\d+\w*|ollama pull [\w.:-]+", x)
             and "=>" not in x and "&&" not in x]
    assert fijos == [], fijos
