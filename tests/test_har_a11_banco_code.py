"""HAR-A11: banco de tareas de Code (crear página, corregir fallo, refactor) con el bucle de producción. Puerta de CI con el
proveedor simulado: todas las tareas pasan, se miden pasos/errores/tiempo y el éxito sale del estado final, no del texto."""
import asyncio
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from eval import code_bench as cb  # noqa: E402


def _correr(tareas, fabrica):
    return asyncio.run(cb.correr(tareas, fabrica))


def test_har_a11_cubre_las_tres_familias_y_cada_tarea_tiene_oraculo_y_checks():
    tareas, sha = cb.cargar_tareas()
    assert {t["familia"] for t in tareas} == {"crear_pagina", "corregir_fallo", "refactor"}
    assert len({t["id"] for t in tareas}) == len(tareas) and len(sha) == 12
    for t in tareas:
        assert t["checks"] and t["oraculo"], t["id"]


def test_har_a11_puerta_ci_con_proveedor_simulado():
    tareas, _ = cb.cargar_tareas()
    filas = _correr(tareas, cb.proveedor_oraculo)
    assert all(f["exito"] for f in filas), [(f["id"], f["fallos"], f["error"]) for f in filas if not f["exito"]]
    for f in filas:
        assert f["rondas"] >= 1 and f["llamadas"] >= 1 and f["segundos"] >= 0
    # el guion de corregir_suma incluye un edit_file ambiguo a propósito: el banco debe contarlo como error de herramienta
    suma = next(f for f in filas if f["id"] == "corregir_suma")
    assert suma["errores_herramienta"] == 1
    assert "apply_patch" in next(f for f in filas if f["id"] == "corregir_off_by_one")["herramientas"]
    r = cb.resumir(filas)
    assert r["global"]["exito"] == 1.0 and set(r["por_familia"]) == {"crear_pagina", "corregir_fallo", "refactor"}


def test_har_a11_decir_hecho_sin_tocar_archivos_es_fracaso():
    from app.agent.loop import ModelReply
    tareas, _ = cb.cargar_tareas()

    def mentiroso(tarea):
        async def chat(messages, opts):
            return ModelReply(content="Listo, he creado y corregido todo.")
        return chat
    filas = _correr(tareas, mentiroso)
    assert not any(f["exito"] for f in filas)
    assert all(f["llamadas"] == 0 for f in filas)


def test_har_a11_resultado_determinista_salvo_tiempos():
    tareas, _ = cb.cargar_tareas()
    quitar = lambda fs: [{k: v for k, v in f.items() if k != "segundos"} for f in fs]  # noqa: E731
    assert quitar(_correr(tareas, cb.proveedor_oraculo)) == quitar(_correr(tareas, cb.proveedor_oraculo))


def test_har_a11_checks_detectan_fallos(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    assert cb.comprobar(tmp_path, [{"tipo": "python", "codigo": "import a\nassert a.f() == 1"}]) == []
    assert cb.comprobar(tmp_path, [{"tipo": "python", "codigo": "import a\nassert a.f() == 2"}])
    assert cb.comprobar(tmp_path, [{"tipo": "existe", "ruta": "no.txt"}])
    assert cb.comprobar(tmp_path, [{"tipo": "cuenta", "ruta": "a.py", "texto": "return", "veces": 1}]) == []


def test_har_a11_cli_ci_escribe_json_y_md_con_sha(tmp_path):
    out = tmp_path / "r.json"
    assert cb.main(["--ci", "--salida", str(out), "--solo", "corregir_suma"]) == 0
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["proveedor"] == "simulado" and res["sha"] and res["tareas_sha"] and len(res["tareas"]) == 1
    assert out.with_suffix(".md").read_text(encoding="utf-8").startswith("# Banco de Code (HAR-A11)")


def test_har_a11_resultados_reales_siguen_ignorados_por_git():
    gi = (RAIZ / ".gitignore").read_text(encoding="utf-8")
    assert "eval/results/*" in gi and "!eval/results/code-bench" not in gi
