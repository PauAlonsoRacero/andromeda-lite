"""UX-011: un entorno por tipo de artefacto. El registro del frontend y los tipos del backend coinciden; cada tipo tiene su
módulo y ningún módulo de tipo importa componentes de otro; el estudio no tiene vistas por tipo incrustadas; ADR del lienzo."""
import re
from pathlib import Path

from app.artifacts import kinds

RAIZ = Path(__file__).resolve().parents[1]
FRONT = RAIZ / "frontend" / "src"
REG = (FRONT / "artifacts" / "registry.js").read_text(encoding="utf-8")


def _registro() -> dict[str, dict]:
    out = {}
    for m in re.finditer(r"\{ id: '(\w+)'.*?layout: '(\w+)'.*?formats: \[([^\]]*)\].*?load: \(\) => import\('\./(\w+)/(\w+)\.jsx'\)", REG, re.S):
        out[m.group(1)] = {"layout": m.group(2), "formats": re.findall(r"'(\w+)'", m.group(3)), "dir": m.group(4), "mod": m.group(5)}
    return out


def test_registro_y_backend_tienen_los_mismos_tipos():
    reg = _registro()
    back = {k.name: k for k in kinds.all_kinds()}
    assert set(reg) == set(back) == {"docs", "slides", "sheet", "data", "design", "whiteboard", "page"}
    for tid, r in reg.items():
        assert set(r["formats"]) <= set(back[tid].formats), f"{tid}: el botón de exportar pediría un formato que el backend no tiene"
        assert r["dir"] == tid


def test_cada_tipo_tiene_su_modulo_y_no_importa_otros_tipos():
    reg = _registro()
    tipos = set(reg)
    for tid, r in reg.items():
        f = FRONT / "artifacts" / tid / f"{r['mod']}.jsx"
        assert f.exists(), f
        for d in (FRONT / "artifacts" / tid).iterdir():
            src = d.read_text(encoding="utf-8")
            for imp in re.findall(r"from '([^']+)'", src):
                m = re.match(r"\.\./(\w+)/", imp)
                assert not (m and m.group(1) in tipos), f"{d.name} importa de otro tipo: {imp}"
                assert "components/ArtifactStudio" not in imp


def test_layouts_del_maestro():
    reg = _registro()
    assert {t for t, r in reg.items() if r["layout"] == "editor"} == {"docs", "sheet", "whiteboard", "page"}
    assert {t for t, r in reg.items() if r["layout"] == "split"} == {"slides", "design", "data"}


def test_el_estudio_es_solo_carcasa():
    src = (FRONT / "components" / "ArtifactStudio.jsx").read_text(encoding="utf-8")
    assert "artifacts/registry.js" in src and "EnvLayout" in src
    for vista in ("function DocsView", "function SlidesView", "function DesignView", "function DataView", "function BoardView", "const TEMPLATES"):
        assert vista not in src


def test_adr_del_lienzo_con_opcion_de_no_adoptar():
    adr = (RAIZ / "docs" / "adr" / "ADR-006-lienzo-artefactos.md").read_text(encoding="utf-8")
    assert "No adoptar" in adr and "Confianza local y remota" in adr and "clave" in adr
