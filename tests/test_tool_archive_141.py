"""Fase 1.2 — resultados recortados se archivan y se leen por partes con read_tool_result."""
import pytest

from app.agent.tools import MAX_RESULT_CHARS, ToolArgError, ToolContext, ToolError, default_registry
from app.core.workspace import Workspace


def _ctx(tmp_path):
    return ToolContext(Workspace(root=tmp_path, versions=False))


def test_un_resultado_grande_se_recorta_con_id_y_se_lee_entero_por_partes(tmp_path):
    texto = "".join(f"linea {i:05d}\n" for i in range(3000))          # ≈ 36 000 caracteres
    (tmp_path / "grande.txt").write_text(texto)
    reg, ctx = default_registry(), _ctx(tmp_path)
    out = reg.call("read_file", {"path": "grande.txt", "limit": 3000}, ctx)
    assert "recortado" in out and 'id="r1"' in out and len(out) < MAX_RESULT_CHARS + 400
    cuerpo = reg.call("read_file", {"path": "grande.txt", "limit": 3000}, ctx)
    # recomponer lo archivado por partes: coincide con el resultado completo original
    partes, off = [], 0
    while True:
        p = reg.call("read_tool_result", {"id": "r1", "offset": off, "limit": 7000}, ctx)
        resto = "\n… [quedan" in p
        partes.append(p.split("\n… [quedan")[0] if resto else p)
        off += len(partes[-1])
        if not resto:
            break
    completo = "".join(partes)
    assert completo.startswith(out.split("\n… [recortado")[0]) and "linea 02999" in completo and len(completo) > 30_000
    assert cuerpo  # la segunda lectura sigue funcionando y archiva con otro id
    assert 'id="r2"' in cuerpo


def test_id_desconocido_da_error_claro_y_leer_un_archivo_no_se_archiva_a_si_mismo(tmp_path):
    reg, ctx = default_registry(), _ctx(tmp_path)
    with pytest.raises(ToolError, match="no hay ningún resultado archivado"):
        reg.call("read_tool_result", {"id": "r9"}, ctx)
    with pytest.raises(ToolArgError):
        reg.call("read_tool_result", {}, ctx)
    ctx.extra["result_archive"] = {"r1": "x" * 20000}
    leido = reg.call("read_tool_result", {"id": "r1", "limit": 20000}, ctx)      # el límite se acota para que quepa con su aviso
    assert leido.startswith("x" * (MAX_RESULT_CHARS - 500)) and "offset=7500" in leido
    assert list(ctx.extra["result_archive"]) == ["r1"]                              # leer un archivado no crea otro archivo


def test_el_archivo_tiene_tope_de_entradas(tmp_path):
    (tmp_path / "g.txt").write_text("x" * 30000)
    reg, ctx = default_registry(), _ctx(tmp_path)
    for _ in range(25):
        reg.call("read_file", {"path": "g.txt"}, ctx)
    assert len(ctx.extra["result_archive"]) == 20 and "r25" in ctx.extra["result_archive"] and "r1" not in ctx.extra["result_archive"]
