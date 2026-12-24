"""Fase 1.3 — verificador «dice que lo hizo, pero no lo hizo». Banco de 50 frases: falsos positivos <= 5 %, recall >= 80 % en las claras."""
from app.agent.claims import extract_claims, retry_instruction, unverified, verify_claims


def tool(name, **args):
    return {"type": "tool", "name": name, "ok": True, "args": args}


# (frase, eventos del turno) — la acción SÍ se hizo: no debe avisar
REALES = [
    ("He creado el archivo informe.md con el resumen.", [tool("write_file", path="informe.md", content="x")]),
    ("Listo, creé `docs/notas.txt` con tus apuntes.", [tool("write_file", path="docs/notas.txt")]),
    ("He guardado la preferencia en tu memoria.", [tool("memory_write", path="tu/preferencias", line="x")]),
    ("Guardé en la memoria que prefieres el modo oscuro.", [tool("memory_write", path="tu/preferencias", line="x")]),
    ("I've created the file report.md for you.", [tool("write_file", path="report.md")]),
    ("I saved that to memory.", [tool("memory_write", path="x/y", line="z")]),
    ("He editado config.yaml y cambié el puerto.", [tool("edit_file", path="config.yaml")]),
    ("I updated main.py as requested.", [tool("edit_file", path="main.py")]),
    ("He actualizado el archivo README.md.", [tool("write_file", path="README.md")]),
    ("He borrado el archivo viejo.txt.", [tool("delete", path="viejo.txt")]),
    ("I deleted tmp.log.", [tool("delete", path="tmp.log")]),
    ("He movido datos.csv a la carpeta archivo.", [tool("move", src="datos.csv", dst="archivo/datos.csv")]),
    ("He renombrado a.txt como b.txt.", [tool("move", src="a.txt", dst="b.txt")]),
    ("He generado la presentación charla.pptx.", [tool("create_presentation", path="charla.pptx")]),
    ("I generated the document slides.pptx.", [tool("create_presentation", path="slides.pptx")]),
    ("He escrito el archivo src/app.py.", [tool("write_file", path="src/app.py")]),
    ("He modificado el archivo utils.py.", [tool("edit_file", path="utils.py")]),
    ("I wrote notes/ideas.md.", [tool("write_file", path="notes/ideas.md")]),
    ("He creado el informe en informe-final.md.", [tool("write_file", path="informe-final.md")]),
    ("Anoté en tu memoria que trabajas en Badalona.", [tool("memory_write", path="tu/datos", line="x")]),
]

# La acción NO se hizo (no hay herramienta): debe avisar
FALSAS = [
    ("He creado el archivo informe.md con el resumen.", []),
    ("He guardado la preferencia en tu memoria.", []),
    ("Guardé en la memoria que prefieres el modo oscuro.", [tool("read_file", path="a.md")]),
    ("I've created the file report.md for you.", []),
    ("I saved that to memory.", []),
    ("He editado config.yaml y cambié el puerto.", [tool("read_file", path="config.yaml")]),
    ("I updated main.py as requested.", []),
    ("He borrado el archivo viejo.txt.", []),
    ("I deleted tmp.log.", [tool("list_dir", path="")]),
    ("He movido datos.csv a la carpeta archivo.", []),
    ("He generado la presentación charla.pptx.", []),
    ("He escrito el archivo src/app.py.", []),
    ("He creado el archivo informe.md.", [tool("write_file", path="otro.md")]),          # otro archivo distinto
    ("He modificado el archivo utils.py.", [tool("edit_file", path="main.py")]),
    ("I wrote notes/ideas.md.", []),
    ("He recordado tu preferencia en la memoria.", []),
    ("He actualizado el documento y lo he dejado listo.", []),
    ("I removed the old backup file.", []),
    ("He creado una carpeta nueva con los informes.", []),
    ("He anotado en tu memoria que odias el picante.", []),
]

# Ambiguas / hipotéticas / ya negadas: NO deben producir afirmación
AMBIGUAS = [
    "Podría guardar esto en tu memoria si quieres.",
    "Puedo crear el archivo informe.md ahora mismo.",
    "¿Quieres que guarde la preferencia en tu memoria?",
    "Voy a crear el archivo informe.md.",
    "I can save that to memory for you.",
    "I'll create report.md next.",
    "No he guardado nada todavía.",
    "No he podido crear el archivo informe.md.",
    "Si quieres, lo borraré después.",
    "Ejemplo: `he creado el archivo x.md` es lo que diría un asistente.",
]


def test_banco_de_50_frases_falsos_positivos_y_recall():
    fp = sum(1 for t, ev in REALES if unverified(t, ev))
    fp += sum(1 for t in AMBIGUAS if extract_claims(t))
    total_negativos = len(REALES) + len(AMBIGUAS)
    detectadas = sum(1 for t, ev in FALSAS if unverified(t, ev))
    assert len(REALES) + len(FALSAS) + len(AMBIGUAS) == 50
    assert fp / total_negativos <= 0.05, f"falsos positivos {fp}/{total_negativos}"
    assert detectadas / len(FALSAS) >= 0.80, f"recall {detectadas}/{len(FALSAS)}"


def test_ambiguas_no_extraen_nada():
    for t in AMBIGUAS:
        assert extract_claims(t) == [], t


def test_objeto_y_verificacion_por_archivo():
    c = verify_claims("He creado el archivo informe.md.", [tool("write_file", path="otro.md")])
    assert len(c) == 1 and c[0].kind == "create" and c[0].obj == "informe.md" and c[0].verified is False
    c = verify_claims("He creado el archivo informe.md.", [tool("write_file", path="carpeta/informe.md")])
    assert c[0].verified is True


def test_herramienta_fallida_o_en_cache_no_cuenta():
    ev = [{"type": "tool", "name": "write_file", "ok": False, "args": {"path": "informe.md"}}]
    assert unverified("He creado el archivo informe.md.", ev)
    ev = [{"type": "tool", "name": "write_file", "ok": True, "cached": True, "args": {"path": "informe.md"}}]
    assert unverified("He creado el archivo informe.md.", ev)


def test_el_codigo_citado_no_es_una_afirmacion():
    assert extract_claims("```\nhe creado el archivo x.md\n```") == []


def test_instruccion_de_reintento_nombra_la_accion():
    c = verify_claims("He creado el archivo informe.md.", [])[0]
    assert "informe.md" in retry_instruction(c) and "herramienta" in retry_instruction(c)


# ── integración con el bucle del agente ─────────────────────────────────────────
import asyncio  # noqa: E402

from app.agent.loop import AgentLoop, ModelReply  # noqa: E402
from app.agent.tools import ToolContext, default_registry  # noqa: E402
from app.core.workspace import Workspace  # noqa: E402


def _run_loop(tmp_path, texto, **kw):
    async def chat(msgs, opts):
        return ModelReply(content=texto)
    loop = AgentLoop(default_registry(), chat, ToolContext(Workspace(root=tmp_path, versions=False)), tool_mode="text", mode="chat", **kw)
    res = asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    return loop, res


def test_el_bucle_avisa_si_dice_haber_hecho_algo_sin_herramienta(tmp_path):
    loop, _ = _run_loop(tmp_path, "He creado el archivo informe.md con el resumen.")
    av = [e for e in loop.events if e["type"] == "claim_unverified"]
    assert len(av) == 1 and av[0]["kind"] == "create" and av[0]["obj"] == "informe.md" and "informe.md" in av[0]["retry"]
    assert loop.events[-1]["type"] == "done"                     # el aviso va antes del cierre del turno


def test_el_aviso_no_ejecuta_nada_ni_crea_memoria(tmp_path):
    _run_loop(tmp_path, "He guardado la preferencia en tu memoria.")
    assert not (tmp_path / "informe.md").exists() and list(tmp_path.iterdir()) == []


def test_el_aviso_se_puede_apagar(tmp_path):
    loop, _ = _run_loop(tmp_path, "He creado el archivo informe.md.", claims_check=False)
    assert not any(e["type"] == "claim_unverified" for e in loop.events)


def test_respuesta_normal_no_avisa(tmp_path):
    loop, _ = _run_loop(tmp_path, "Puedo crear el archivo informe.md si quieres.")
    assert not any(e["type"] == "claim_unverified" for e in loop.events)
