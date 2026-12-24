"""Fase 13 (maestro 1.2) · herramientas bajo demanda: selector unificado (H2), carga diferida (H3), salidas grandes (H5)."""
import asyncio
import types

import pytest


def T(name, desc, server="x", schema=None, **kw):
    return types.SimpleNamespace(name=name, description=desc, server_id=server, input_schema=schema or {}, annotations={}, **kw)


CAT = [
    T("git_status", "Muestra el estado del repositorio Git"), T("git_commit", "Registra los cambios en un commit"),
    T("send_email", "Envía un correo electrónico por Gmail"), T("list_events", "Lista los eventos del calendario de Google"),
    T("create_event", "Crea un evento en el calendario"), T("convert_document", "Convierte documentos entre formatos markdown html docx pdf"),
    T("search_issues", "Busca incidencias en Linear"), T("fetch", "Fetches a URL from the internet"),
    T("get_current_time", "Get current time in a timezone"),
    T("write_file", "Crea un archivo", "filesystem"), T("edit_file", "Edita un archivo", "filesystem"), T("read_file", "Lee un archivo", "builtin-fs"),
]


def names(xs):
    return [t.name for t in xs]


# ── H2: selector unificado y reglas en config ─────────────────────────────────────────────────────────────────
def test_las_reglas_fijas_estan_en_config_y_se_cargan():
    from pathlib import Path

    import yaml

    from app.mcp.tool_select import load_routing
    y = yaml.safe_load(Path("config/tool_routing.yaml").read_text(encoding="utf-8"))
    for k in ("write_tools", "excluded_servers", "web_tool_hints", "time_rule", "weights", "min_score", "k_by_size"):
        assert k in y
    assert load_routing()["write_tools"] == y["write_tools"]


def test_archivo_de_rutas_roto_o_ausente_usa_los_valores_embebidos(tmp_path):
    from app.mcp.tool_select import load_routing
    (tmp_path / "r.yaml").write_text("write_tools: 'esto no es una lista'\n:::\n", encoding="utf-8")
    cfg = load_routing(tmp_path / "r.yaml")
    assert "write_file" in cfg["write_tools"]                       # tipo erróneo → se ignora, se mantiene el valor seguro
    assert "write_file" in load_routing(tmp_path / "no_existe.yaml")["write_tools"]


def test_cada_regla_fija():
    from app.mcp.tool_select import select
    assert not any(n in names(select(CAT, "write edit file create overwrite")) for n in ("write_file", "edit_file"))   # escritura fuera
    assert "read_file" not in names(select(CAT, "lee el archivo notas"))                                             # servidor excluido
    assert select(CAT, "busca en internet cuando sale el gta 6") == []                                               # web sin URL
    assert names(select(CAT, "lee https://a.com/x")) == ["fetch"]                                                    # web con URL
    assert names(select(CAT, "dime la hora en Tokio")) == ["get_current_time"]                                       # hora → tiempo
    assert select(CAT, "hola, cómo estás") == [] and select(CAT, "explica punteros en C") == []                       # charla → nada


def test_espanol_con_acentos_y_plurales():
    from app.mcp.tool_select import select
    assert names(select(CAT, "envíale un correo a Marta")) == ["send_email"]
    assert names(select(CAT, "¿qué eventos tengo en el calendario?"))[:2] == ["create_event", "list_events"] or "list_events" in names(select(CAT, "¿qué eventos tengo en el calendario?"))
    assert "search_issues" in names(select(CAT, "busca las incidencias abiertas"))


def test_gana_a_la_coincidencia_de_palabras_por_nombre_y_pista():
    """El selector antiguo exigía ≥2 palabras de ≥4 letras: «git» (3) o una sola palabra clave no activaba nada."""
    from app.mcp.tool_select import select
    assert "git_commit" in names(select(CAT, "haz un commit"))
    con_pista = [T("zx_tool", "Hace cosas", search_hint="facturas contabilidad")] + CAT
    assert names(select(con_pista, "mira mis facturas"))[:1] == ["zx_tool"]


def test_k_y_tamano_del_modelo():
    from app.mcp.tool_select import load_routing, size_band
    cfg = load_routing()
    assert [size_band(x, cfg) for x in (None, 3.8, 9, 12, 27)] == ["small", "small", "small", "mid", "large"]
    muchas = [T(f"correo_{i}", "enviar") for i in range(20)]
    from app.mcp.tool_select import select
    assert len(select(muchas, "envía un correo", params_b=3)) == cfg["k_by_size"]["small"]
    assert len(select(muchas, "envía un correo", params_b=27)) == cfg["k_by_size"]["large"]


def test_select_tools_conserva_su_firma():
    from app.mcp.executor import select_tools
    assert names(select_tools(CAT, "lee https://a.com")) == ["fetch"]


# ── H3: carga diferida ────────────────────────────────────────────────────────────────────────────────────────
SCHEMA = {"type": "object", "properties": {"to": {"type": "string"}, "count": {"type": "integer"}}, "required": ["to"]}


def _box(prompt="envía un correo"):
    from app.mcp.deferred import DeferredToolbox
    cat = [T("send_email", "Envía un correo electrónico", schema=SCHEMA, search_hint="mail gmail")] + CAT[:2] + CAT[7:]
    return DeferredToolbox(cat, prompt)


def test_anuncio_estable_y_sin_herramientas_de_politica():
    b = _box("hola")
    a1 = b.announce()
    assert "send_email (mail gmail)" in a1 and "write_file" not in a1 and "fetch" not in a1     # fetch: sin URL en el mensaje
    b.search("select:send_email")
    assert b.announce() == a1                                                                   # cargar no cambia el prefijo (caché KV)
    assert "fetch" in _box("mira https://a.com").announce()


def test_busqueda_select_palabras_y_obligatorios():
    b = _box()
    r = b.search("correo")
    assert "send_email" in r and '"input_schema"' in r and "send_email" in b.loaded
    b2 = _box()
    assert "git_commit" in b2.search("select:git_commit,no_existe") and list(b2.loaded) == ["git_commit"]
    b3 = _box()
    r3 = b3.search("+gmail commit")
    assert "send_email" in r3 and "git_commit" not in r3                                          # +término obligatorio: sin «gmail» no entra
    assert "send_email" in _box().search("+gmail correo")
    assert len(_box().search("git correo estado", max_results=1).splitlines()) == 2               # cabecera + 1 herramienta


def test_llamar_sin_cargar_no_ejecuta_y_pide_buscar_primero():
    b = _box()
    assert "buscar_herramientas" in b.check_call("send_email") and "No existe" in b.check_call("inventada")
    assert b.check_call("write_file").startswith("No existe")                                    # la escritura nunca está disponible
    b.search("select:send_email")
    assert b.check_call("send_email") is None


def test_si_no_encuentra_nada_ofrece_la_lista_completa_una_sola_vez():
    b = _box()
    r1 = b.search("zzzz qqqq")
    assert "TODAS" in r1 and "send_email" in r1
    assert "TODAS" not in b.search("zzzz qqqq")


def test_tipos_como_cadenas_se_corrigen_y_los_reintentos_se_agotan():
    b = _box()
    b.search("select:send_email")
    args, err = b.prepare_args("send_email", {"to": "a@b.c", "count": "5"})
    assert err is None and args["count"] == 5
    for _ in range(3):
        _, err = b.prepare_args("send_email", {"to": "a@b.c", "count": "muchos"})
        assert err and "count" in err
    _, err = b.prepare_args("send_email", {"to": "a@b.c", "count": "muchos"})
    assert err and "NO se ejecuta" in err                                                        # V2-HAR-01: agotar reintentos NUNCA permite ejecutar


class FakeManager:
    def __init__(self, tools):
        self.tools, self.llamadas = tools, []

    async def call_tool(self, name, args):
        from app.mcp.protocol import MCPResult
        self.llamadas.append((name, args))
        return MCPResult(tool_name=name, server_id="x", content=[{"type": "text", "text": f"ok {name}" + self.extra if hasattr(self, "extra") else f"ok {name}"}])


def _run(ex, calls):
    msgs, log = [], []
    asyncio.run(ex._run_tool_calls(calls, msgs, "resp", log))
    return msgs, log


def _aprobado(monkeypatch):
    """SEC-07 (v10): una herramienta de un conector no verificado que actúa fuera (enviar un correo) pide aprobación, como en
    el agente. Estas pruebas miden la carga diferida y el volcado a archivo, no los permisos: la aprobación se da aquí."""
    from app.core import permissions as _perm
    real = _perm.check

    def _check(call, *a, **k):
        d = real(call, *a, **k)
        return _perm.Decision("allow", "aprobada en la prueba", d.risk, d.digest) if d.kind == "ask" else d
    monkeypatch.setattr(_perm, "check", _check)


def test_executor_diferido_busca_carga_y_ejecuta_sin_contaminar(monkeypatch):
    _aprobado(monkeypatch)
    from app.mcp.deferred import DeferredToolbox
    from app.mcp.executor import MCPExecutor
    cat = [T("send_email", "Envía un correo", schema=SCHEMA), T("git_commit", "commit")]
    m = FakeManager(cat)
    ex = MCPExecutor(m, tools=[], deferred=DeferredToolbox(cat, "correo"))
    _, log = _run(ex, [{"name": "send_email", "input": {"to": "a"}}])
    assert m.llamadas == [] and log[0]["is_error"] and "buscar_herramientas" in log[0]["result"] or log[0]["blocked"]
    _run(ex, [{"name": "buscar_herramientas", "input": {"consulta": "select:send_email"}}])
    assert ex._contaminado is False                                                              # buscar herramientas no es contenido externo
    _run(ex, [{"name": "send_email", "input": {"to": "a"}}])
    assert m.llamadas == [("send_email", {"to": "a"})] and ex._contaminado is True
    assert "send_email" in ex._tools_system_injection() and "buscar_herramientas" in ex._tools_system_injection()


# ── H5: salidas grandes ───────────────────────────────────────────────────────────────────────────────────────
def test_salida_grande_va_a_archivo_con_resumen_y_ruta(tmp_path, monkeypatch):
    from app.mcp.spill import maybe_spill
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    corto, rel = maybe_spill("hola", "t", 100)
    assert corto == "hola" and rel is None
    grande = "\n".join(f"línea {i} " + "x" * 20 for i in range(5000))                           # ~130 k caracteres
    texto, rel = maybe_spill(grande, "mi tool/ñ", 8000)
    assert rel and rel.startswith(".andromeda/tool-output/") and (tmp_path / rel).read_text(encoding="utf-8") == grande
    assert len(texto) < 3000 and "línea 0" in texto and "línea 4999" not in texto and "read_file" in texto and rel in texto


def test_read_file_lee_tramos(tmp_path, monkeypatch):
    from app.mcp import builtin_tools as bt
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    (tmp_path / "g.txt").write_text("\n".join(f"l{i}" for i in range(1, 101)), encoding="utf-8")
    r = asyncio.run(bt.call_builtin("read_file", {"path": "g.txt", "offset": 10, "limit": 3})) if asyncio.iscoroutinefunction(bt.call_builtin) \
        else bt.call_builtin("read_file", {"path": "g.txt", "offset": 10, "limit": 3})
    assert r.text.startswith("[líneas 10-12 de 100]") and "l10\nl11\nl12" in r.text and "l13" not in r.text
    r0 = asyncio.run(bt.call_builtin("read_file", {"path": "g.txt"})) if asyncio.iscoroutinefunction(bt.call_builtin) else bt.call_builtin("read_file", {"path": "g.txt"})
    assert "l100" in r0.text and "[líneas" not in r0.text                                          # sin offset: como siempre


def test_el_executor_guarda_la_salida_grande_y_ofrece_read_file(tmp_path, monkeypatch):
    _aprobado(monkeypatch)
    from app.mcp.executor import MCPExecutor
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    rf = T("read_file", "Lee un archivo", "builtin-fs")
    cat = [T("big", "devuelve mucho"), rf]
    m = FakeManager(cat)
    m.extra = " " + "z" * 50000
    ex = MCPExecutor(m, tools=[cat[0]], spill_limit=8000)
    msgs, _ = _run(ex, [{"name": "big", "input": {}}])
    assert "Salida grande" in msgs[-1]["content"] and len(msgs[-1]["content"]) < 3500          # 50 k caracteres → resumen
    assert rf in ex._tools                                                                          # ahora el modelo puede leer tramos
    assert list((tmp_path / ".andromeda/tool-output").glob("*.txt"))


# ── modos ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_modos_select_on_demand_y_auto(monkeypatch):
    from app.mcp.mode import configured_mode, plan
    assert configured_mode({}) == "select" and configured_mode({"tool_mode": "on_demand"}) == "on_demand" and configured_mode({"tool_mode": "x"}) == "select"
    monkeypatch.setenv("ANDROMEDA_TOOL_MODE", "auto")
    assert configured_mode({}) == "auto"
    modo, sel, d = plan(CAT, "envíale un correo", "qwen3:8b", mode="select")
    assert modo == "select" and names(sel) == ["send_email"] and d is None
    modo, sel, d = plan(CAT, "envíale un correo", "qwen3:8b", mode="on_demand")
    assert modo == "on_demand" and sel == [] and d is not None
    modo, sel, d = plan(CAT, "hola", "qwen3:8b", mode="on_demand")
    assert modo == "select" and sel == [] and d is None                                            # charla: sin herramientas ni anuncio
    grandes = [T(f"correo_{i}", "enviar " + "palabra " * 400) for i in range(12)]
    assert plan(grandes, "envía un correo", "qwen3:8b", mode="auto", num_ctx=8192)[0] == "on_demand"   # supera el presupuesto
    assert plan(CAT, "envíale un correo", "qwen3:8b", mode="auto", num_ctx=32768)[0] == "select"


def test_substring_match_is_prefix_only():
    """Hallazgo del banco H1: «escribe» puntuaba contra «describe_instances» por subcadena."""
    import types
    from app.mcp import tool_select as ts
    t = types.SimpleNamespace(name="describe_instances", description="Describe instancias EC2.", server_id="aws", annotations={}, input_schema={})
    assert ts.select([t], "escribe un poema corto sobre el mar") == []


def test_search_max_results_non_numeric_does_not_raise():
    b = _box()
    for bad in ("tres", "", None, "3.5", [], {}, float("nan")):
        assert isinstance(b.search("correo", max_results=bad), str)
    assert len(b.search("git correo estado", max_results="1").splitlines()) == 2
