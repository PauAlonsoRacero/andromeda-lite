"""Lote CATALOGO-CANDIDATOS-30NOV: modelos nuevos en el catálogo como «sin medir», con licencia y fuente, y su paso por la
evaluación automática (solo si están instalados; nunca se descarga nada)."""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))
from app.core.model_catalog import CATALOG, candidatos_eval, enrich_model  # noqa: E402
from eval import evaluar as E  # noqa: E402

spec = importlib.util.spec_from_file_location("check_model_catalog", ROOT / "scripts" / "check_model_catalog.py")
chk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chk)

CAMPOS_MEDIDOS = {"clase", "coste", "herramientas", "digest", "motivo_clase", "est_tokens_per_sec_medido"}


def _fichas():
    return [m for m in CATALOG if m.get("eval_candidato")]


def test_candidatos_existen_y_son_unicos():
    c = candidatos_eval()
    assert len(c) >= 6 and len(c) == len(set(c))
    # 15-dic: ministral-3, devstral-small-2 y laguna-xs.2 salen de la biblioteca (superados en su tier; ver test_biblioteca_15dic.py)
    assert {"granite4.1:3b", "qwen3-vl:8b", "ornith-1.5:9b", "inkling-2-mini:26b-a5b", "qwen4:35b-a3b"} <= set(c)
    assert not {"laguna-xs.2", "ministral-3:3b", "ministral-3:14b", "devstral-small-2:24b"} & set(c)


def test_todo_candidato_es_sin_medir_con_licencia_y_fuente():
    for m in _fichas():
        assert m["medicion"] == "sin medir", m["name"]
        assert m.get("license") and m.get("source"), m["name"]
        assert not (CAMPOS_MEDIDOS & set(m)), m["name"]                       # nada medido inventado en el catálogo
        b = m.get("benchmarks_publicos")
        if b:
            assert b.get("fuente"), m["name"]                                  # cifra pública siempre con su fuente
            assert all(isinstance(v, (int, float)) for k, v in b.items() if k != "fuente")


def test_candidatos_pasan_la_guardia_de_licencias():
    assert chk.check_licenses(_fichas()) == []
    assert chk.main(["--offline"]) == 0


def test_los_perfiles_medidos_no_incluyen_candidatos_sin_medir():
    perf = json.loads((ROOT / "config/skills/llm/perfiles-modelos.json").read_text(encoding="utf-8"))["modelos"]
    assert not set(perf) & set(candidatos_eval())                             # perfiles-modelos.json = solo cifras medidas


def test_instalados_normaliza_latest_y_separa_los_que_faltan(monkeypatch):
    import app.core.model_catalog as mc
    monkeypatch.setattr(mc, "candidatos_eval", lambda: ["sin-etiqueta", "granite4.1:3b", "qwen3-vl:8b"])   # un candidato sin «:tag»
    si, no = E.candidatos_instalados([{"name": "sin-etiqueta:latest"}, {"name": "granite4.1:3b"}, {"name": "otro:1b"}])
    assert set(si) == {"sin-etiqueta:latest", "granite4.1:3b"}
    assert "sin-etiqueta" not in no and "granite4.1:3b" not in no and "qwen3-vl:8b" in no


def test_listado_da_pull_solo_de_lo_que_falta_y_cabe():
    txt = E.listar_candidatos([{"name": "granite4.1:3b"}], 16.0)
    assert "ollama pull granite4.1:3b" not in txt                             # ya instalado
    assert "ollama pull qwen3.5:4b" in txt                                    # falta y cabe en 16 GB
    assert "ollama pull nemotron3:33b" not in txt                             # no cabe en 16 GB (estimación del catálogo)
    assert "ESTIMACIÓN" in txt


def test_estimacion_del_catalogo_coherente_con_lo_que_dice_ollama():
    for n in ("ornith-1.5:9b", "inkling-2-mini:26b-a5b", "qwen4:35b-a3b"):
        m = next(x for x in CATALOG if x["name"] == n)
        assert enrich_model(m)["vram_estimated_gb"] >= m["size_gb"]           # nunca menos que la descarga


def test_cli_listar_y_candidatos_sin_instalados(monkeypatch, capsys):
    monkeypatch.setattr(E, "_tags", lambda base: [{"name": "ornith-1.5:9b"}])
    assert E.main(["--listar-candidatos", "--memoria-gb", "24"]) == 0
    out = capsys.readouterr().out
    assert "ornith-1.5:9b" in out and "ollama pull ornith-1.5:9b" not in out
    monkeypatch.setattr(E, "_tags", lambda base: [])
    assert E.main(["--modo", "rapido", "--candidatos", "--estimar"]) == 3     # ninguno instalado: no hay nada que medir
    assert "Candidatos sin instalar" in capsys.readouterr().out
