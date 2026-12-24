"""24-dic: el diario de acciones. Cada acción que escribe se apunta antes; tras un cierre a la fuerza se comprueba qué pasó y no se repite."""
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agent import effect_journal as ej
from app.agent.loop import AgentLoop, ModelReply
from app.agent.permissions import PermissionEngine
from app.agent.tools import Tool, ToolContext, default_registry
from app.core.workspace import Workspace
from app.data import file_evidence as fe

RAIZ = Path(__file__).resolve().parents[1]
DOC = {"path": "outputs/n.docx", "spec": {"version": 1, "format": "docx", "title": "T", "blocks": [{"type": "paragraph", "text": "Hola."}]}}
# herramienta → (argumentos, cómo se cuenta que se hizo exactamente una vez)
ARCHIVOS = {
    "write_file": ({"path": "nuevo.txt", "content": "hola"}, lambda w: (w / "nuevo.txt").read_text() == "hola"),
    "edit_file": ({"path": "a.txt", "find": "x", "replace": "xx"}, lambda w: (w / "a.txt").read_text() == "xx\n"),
    "apply_patch": ({"path": "a.txt", "patch": "@@ -1 +1,2 @@\n x\n+y\n"}, lambda w: (w / "a.txt").read_text() == "x\ny\n"),
    "copy": ({"src": "a.txt", "dst": "b.txt"}, lambda w: (w / "a.txt").exists() and (w / "b.txt").read_text() == "x\n"),
    "copy_dir": ({"src": "d", "dst": "d2"}, lambda w: (w / "d/f.txt").exists() and (w / "d2/f.txt").exists()),
    "move": ({"src": "a.txt", "dst": "b.txt"}, lambda w: not (w / "a.txt").exists() and (w / "b.txt").read_text() == "x\n"),
    "move_dir": ({"src": "d", "dst": "d2"}, lambda w: not (w / "d").exists() and (w / "d2/f.txt").exists()),
    "delete": ({"path": "a.txt"}, lambda w: not (w / "a.txt").exists() and len(list((w / ".andromeda_trash").iterdir())) == 1),
    "delete_dir": ({"path": "d"}, lambda w: not (w / "d").exists() and len(list((w / ".andromeda_trash").iterdir())) == 1),
    "create_presentation": ({"path": "n.pptx", "content": "# T\n\n## Uno\n- a"}, lambda w: (w / "n.pptx").stat().st_size > 0),
    "create_document": (DOC, lambda w: (w / "outputs/n.docx").stat().st_size > 0),
}
PUNTOS = ("antes_de_apuntar", "apuntada_sin_empezar", "a_mitad", "hecha_sin_resultado", "resultado_sin_guardar_paso")
NOMBRE = {"copy_dir": "copy", "move_dir": "move", "delete_dir": "delete"}


def registro():
    from app.agent.docgen import register_docgen_tools
    from app.agent.presentations import register_presentation_tools
    from app.execution.tools import register_patch_tool
    reg = default_registry()
    register_patch_tool(reg)
    register_docgen_tools(reg)
    register_presentation_tools(reg)

    def anota(ctx, a):                                             # una orden o un servicio: su efecto no pasa por Workspace
        with open(ctx.workspace.root / "enviados.log", "a", encoding="utf-8") as f:
            f.write(a["x"] + "\n")
        return "enviado"
    obj = {"type": "object", "properties": {"x": {"type": "string"}}, "required": ["x"]}
    reg.register(Tool("run_command", "d", obj, anota))
    reg.register(Tool("mcp__correo__enviar", "d", obj, anota, external=True))
    return reg


def preparar(ws):
    (ws / "d").mkdir(parents=True)
    (ws / "a.txt").write_text("x\n")
    (ws / "d/f.txt").write_text("f")


def bucle(ws, run_id, *llamadas, conv="c1", desde="", **kw):
    it = iter([*[ModelReply("", [{"name": n, "arguments": a}]) for n, a in llamadas], *[ModelReply("fin")] * 5])

    async def chat(_m, _o):
        return next(it)
    ctx = ToolContext(Workspace(root=ws), extra={ej.FROM: desde} if desde else {})
    return AgentLoop(registro(), chat, ctx, run_id=run_id, conv_id=conv, max_rounds=8, claims_check=False, **kw)


def corre(lp, texto="haz algo"):
    asyncio.run(lp.run([{"role": "user", "content": texto}]))
    return [e for e in lp.events if e["type"] == "tool"]


HIJO = textwrap.dedent("""
    import json, os, signal, sys
    sys.path[:0] = [{raiz!r}, {raiz!r} + "/backend", {raiz!r} + "/tests"]
    import test_effect_journal_24dic as t
    from pathlib import Path
    from app.agent import effect_journal as ej
    def muere(*a, **k):
        os.kill(os.getpid(), getattr(signal, "SIGKILL", signal.SIGTERM))
    J, punto = ej.ToolEffectJournal, sys.argv[1]
    if punto == "antes_de_apuntar":
        J.begin = muere
    elif punto == "apuntada_sin_empezar":
        b = J.begin
        J.begin = lambda *a, **k: (b(*a, **k), muere())
    elif punto == "a_mitad":
        if sys.argv[2] in t.ARCHIVOS:
            p = J.plan
            J.plan = lambda *a, **k: (p(*a, **k), muere())
        else:
            J.confirm = muere
    elif punto == "hecha_sin_resultado":
        J.confirm = muere
    else:
        c = J.confirm
        J.confirm = lambda *a, **k: (c(*a, **k), muere())
    n = sys.argv[2]
    args = t.ARCHIVOS[n][0] if n in t.ARCHIVOS else {{"x": "hola"}}
    t.corre(t.bucle(Path(sys.argv[3]), "r1", (t.NOMBRE.get(n, n), args)))
    print("no murió")
""")


def matar(tmp_path, punto, herramienta):
    """Un proceso de verdad que hace la acción y se cierra a la fuerza (SIGKILL) en ese punto."""
    ws = tmp_path / "ws"
    preparar(ws)
    env = {**os.environ, "ANDROMEDA_DATA_DIR": str(tmp_path / "datos"), "ANDROMEDA_KEEP_TEST_DATA": "1"}
    r = subprocess.run([sys.executable, "-c", HIJO.format(raiz=str(RAIZ)), punto, herramienta, str(ws)], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode != 0 and "no murió" not in r.stdout, r.stderr[-1500:]
    return ws


@pytest.fixture
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.delenv("ANDROMEDA_EFFECT_LEDGER", raising=False)
    return tmp_path / "datos"


def aprobador(respuesta, vistas):
    async def f(req):
        vistas.append(req)
        return respuesta
    return f


# ── cierres a la fuerza ──────────────────────────────────────────────────────
@pytest.mark.parametrize("punto", PUNTOS)
def test_cerrar_a_la_fuerza_con_cada_cambio_de_archivos(tmp_path, datos, punto):
    """0 repetidas y 0 perdidas: al volver, el modelo pide lo mismo y el resultado es el de haberlo hecho una sola vez, sin preguntar."""
    for n, (args, bien) in ARCHIVOS.items():
        base = tmp_path / n
        base.mkdir()
        os.environ["ANDROMEDA_DATA_DIR"] = str(base / "datos")          # la restaura monkeypatch (fixture `datos`)
        ws = matar(base, punto, n)
        (ev,) = corre(bucle(ws, "r2", (NOMBRE.get(n, n), args), desde="r1"))
        assert ev["ok"], (n, ev)
        assert bien(ws), n
        hecha = punto in ("hecha_sin_resultado", "resultado_sin_guardar_paso")
        assert ("no se repite" in ev["result"]) is hecha, (n, ev["result"])


@pytest.mark.parametrize("herramienta", ["run_command", "mcp__correo__enviar"])
@pytest.mark.parametrize("punto", PUNTOS)
def test_cerrar_a_la_fuerza_con_una_orden_o_un_servicio(tmp_path, datos, punto, herramienta):
    ws = matar(tmp_path, punto, herramienta)
    log = ws / "enviados.log"
    antes = log.read_text() if log.exists() else ""
    vistas = []
    (ev,) = corre(bucle(ws, "r2", (herramienta, {"x": "hola"}), desde="r1", approver=aprobador(False, vistas)))
    if punto == "antes_de_apuntar":
        assert ev["ok"] and not vistas and log.read_text() == "hola\n"
    elif punto == "resultado_sin_guardar_paso":
        assert ev["ok"] and not vistas and "no se repite" in ev["result"] and log.read_text() == "hola\n"
    else:
        assert not ev["ok"] and len(vistas) == 1 and "INCIERTO" in vistas[0].reason
        assert (log.read_text() if log.exists() else "") == antes, "sin permiso no se repite"
        vistas.clear()                                              # otro intento: esta vez la persona dice que sí
        (ev,) = corre(bucle(ws, "r3", (herramienta, {"x": "hola"}), desde="r2", approver=aprobador(True, vistas)))
        assert ev["ok"] and len(vistas) == 1 and log.read_text() == antes + "hola\n"


# ── qué se pregunta y qué no ─────────────────────────────────────────────────
def cortar(ws, nombre, args, hacer=True):
    """Deja una acción sin resultado, como si el proceso hubiera muerto."""
    lp = bucle(ws, "r1")
    j = ej.of(lp)
    _a, h = j.begin(nombre, args, root=str(ws))
    if hacer:
        ej.run_noted(j, h, lambda: lp.registry.call(nombre, args, lp.ctx))
    ej._ALIVE.discard(h["idem_key"])
    return h


@pytest.fixture
def ws(tmp_path, datos):
    preparar(tmp_path / "ws")
    return tmp_path / "ws"


def test_si_el_archivo_cambio_despues_se_pregunta(ws):
    a = {"path": "a.txt", "content": "nuevo"}
    cortar(ws, "write_file", a)
    (ws / "a.txt").write_text("lo cambié yo")
    vistas = []
    (ev,) = corre(bucle(ws, "r2", ("write_file", a), desde="r1", approver=aprobador(False, vistas)))
    assert len(vistas) == 1 and "ni como antes ni como iba a quedar" in vistas[0].reason
    assert not ev["ok"] and (ws / "a.txt").read_text() == "lo cambié yo"


@pytest.mark.parametrize("modo", ["accept_edits", "auto", "ask"])
def test_una_sola_tarjeta_aunque_hubiera_permiso(ws, modo):
    """La duda va en la misma tarjeta de permiso: ni dos preguntas, ni ninguna porque el modo ya lo permitiera."""
    a = {"path": "a.txt", "content": "nuevo"}
    cortar(ws, "write_file", a)
    (ws / "a.txt").write_text("otro")
    vistas = []
    lp = bucle(ws, "r2", ("write_file", a), desde="r1", approver=aprobador(True, vistas))
    lp.engine = PermissionEngine(lp.registry, lp.ctx.workspace, mode=modo)
    (ev,) = corre(lp)
    assert len(vistas) == 1 and "INCIERTO" in vistas[0].reason and ev["ok"] and (ws / "a.txt").read_text() == "nuevo"


def test_servicio_con_el_mensaje_redactado_de_otra_forma_tambien_pregunta(ws):
    cortar(ws, "mcp__correo__enviar", {"x": "Hola, Ana"})
    vistas = []
    corre(bucle(ws, "r2", ("mcp__correo__enviar", {"x": "Hola Ana:"}), desde="r1", approver=aprobador(False, vistas)))
    assert len(vistas) == 1 and (ws / "enviados.log").read_text() == "Hola, Ana\n"


def test_otra_orden_no_pregunta(ws):
    cortar(ws, "run_command", {"x": "uno"})
    (ev,) = corre(bucle(ws, "r2", ("run_command", {"x": "dos"}), desde="r1"))
    assert ev["ok"]


def test_la_pregunta_de_una_orden_dice_que_archivos_cambiaron(ws):
    os.utime(ws / "a.txt", (1, 1))
    cortar(ws, "run_command", {"x": "uno"})
    vistas = []
    corre(bucle(ws, "r2", ("run_command", {"x": "uno"}), desde="r1", approver=aprobador(False, vistas)))
    assert "enviados.log" in vistas[0].reason and "a.txt" not in vistas[0].reason


def test_repetir_en_el_mismo_trabajo_no_se_bloquea(ws):
    corre(lp := bucle(ws, "r1", ("run_command", {"x": "t"}), ("run_command", {"x": "t"})))
    assert (ws / "enviados.log").read_text() == "t\nt\n" and all(e["ok"] for e in lp.events if e["type"] == "tool")


def test_lo_que_el_modelo_ya_tiene_delante_se_puede_volver_a_pedir(ws):
    """Tras «Continuar» con los pasos recuperados, volver a pasar las pruebas es una decisión nueva, no una repetición."""
    lp = bucle(ws, "r1", ("run_command", {"x": "pytest"}))
    corre(lp)
    ej.of(lp).seen()                                                # el paso quedó guardado con su resultado
    (ev,) = corre(bucle(ws, "r2", ("run_command", {"x": "pytest"}), desde="r1"))
    assert ev["ok"] and "no se repite" not in ev["result"] and (ws / "enviados.log").read_text() == "pytest\npytest\n"


def test_un_segundo_corte_no_pierde_la_pista_del_primero(ws):
    cortar(ws, "run_command", {"x": "uno"})
    corre(bucle(ws, "r2", desde="r1"))                              # se reanuda y vuelve a cortarse sin llegar a pedirla
    vistas = []
    corre(bucle(ws, "r3", ("run_command", {"x": "uno"}), desde="r2", approver=aprobador(False, vistas)))
    assert len(vistas) == 1 and (ws / "enviados.log").read_text() == "uno\n"


def test_los_agentes_apuntan_en_el_diario_del_chat(ws):
    padre = bucle(ws, "r1")
    ej.of(padre)
    hijo = bucle(ws, "", ("write_file", {"path": "h.txt", "content": "1"}))
    hijo.ctx.extra[ej.KEY] = padre.ctx.extra[ej.KEY]
    corre(hijo)
    assert [r["name"] for r in ej.of(padre)._rows("WHERE run_id=?", ("r1",))] == ["write_file"]


# ── si no se puede apuntar ───────────────────────────────────────────────────
@pytest.mark.parametrize("donde", ["begin", "plan"])
def test_sin_poder_apuntar_la_accion_no_empieza_y_se_explica(ws, monkeypatch, donde):
    lp = bucle(ws, "r1", ("write_file", {"path": "a.txt", "content": "nuevo"}))
    repo = ej.of(lp).repo
    real, veces = repo._tx, []

    def tx():
        veces.append(1)
        if len(veces) > (0 if donde == "begin" else 1):
            raise sqlite3.OperationalError("database or disk is full")
        return real()
    monkeypatch.setattr(repo, "_tx", tx)
    (ev,) = corre(lp)
    assert not ev["ok"] and "no se ha hecho nada" in ev["result"] and "disk is full" in ev["result"]
    assert (ws / "a.txt").read_text() == "x\n"


def test_un_diario_danado_se_aparta_y_se_puede_seguir(ws, datos):
    datos.mkdir(exist_ok=True)
    (datos / ej.FILE).write_bytes(b"esto no es una base de datos" * 200)
    (ev,) = corre(bucle(ws, "r1", ("write_file", {"path": "a.txt", "content": "nuevo"})))
    assert ev["ok"] and (datos / f"{ej.FILE}.damaged").exists()


# ── privacidad ───────────────────────────────────────────────────────────────
def test_en_incognito_nada_llega_al_disco(ws, datos):
    lp = bucle(ws, "r1", ("write_file", {"path": "a.txt", "content": "nuevo"}), incognito=True)
    (ev,) = corre(lp)
    assert ev["ok"] and len(ej.of(lp)._rows("WHERE 1", ())) == 1 and not (datos / ej.FILE).exists()


def test_no_se_guarda_contenido_ni_ordenes_ni_claves(ws, datos):
    clave = "sk-" + "a1B2c3D4e5F6g7H8i9J0"
    corre(bucle(ws, "r1", ("write_file", {"path": "a.txt", "content": "TEXTO-PRIVADO"}), ("run_command", {"x": "ORDEN-PRIVADA"}),
                ("write_file", {"path": f"{clave}.txt", "content": "1"})))
    crudo = b"".join(f.read_bytes() for f in datos.glob(ej.FILE + "*"))
    assert b"a.txt" in crudo
    for x in ("TEXTO-PRIVADO", "ORDEN-PRIVADA", clave):
        assert x.encode() not in crudo


def test_se_borra_con_la_conversacion_y_caduca(ws, datos):
    corre(bucle(ws, "r1", ("write_file", {"path": "a.txt", "content": "1"})))
    corre(bucle(ws, "r2", ("write_file", {"path": "a.txt", "content": "2"}), conv="c2"))
    repo = ej.repository(datos)

    def quedan():
        return [r[0] for r in repo._db.execute("SELECT run_id FROM effects ORDER BY run_id")]
    ej.purge(datos, "c1")
    assert quedan() == ["r2"]
    repo._db.execute("UPDATE effects SET updated=?", (time.time() - 8 * 86400,))
    ej._REPOS.pop(str((datos / ej.FILE).resolve()))
    repo = ej.repository(datos)
    assert quedan() == []


# ── «Reanudar» de principio a fin ────────────────────────────────────────────
def test_la_tarjeta_y_el_mensaje_dicen_lo_comprobado(ws, datos):
    """El registro de eventos perdió el aviso de la última acción (se escribe en cola): el diario la conserva."""
    from fastapi.testclient import TestClient

    from app import create_app
    cortar(ws, "write_file", {"path": "a.txt", "content": "nuevo"})
    cortar(ws, "delete", {"path": "d"}, hacer=False)
    cortar(ws, "run_command", {"x": "ORDEN"})
    with TestClient(create_app()) as c:
        from app.eventlog import get_eventlog
        (getattr(c.app.state, "event_log", None) or get_eventlog(datos)).append("c1", "state_change", {"state": "started"}, run_id="r1")
        (run,) = c.get("/api/session/c1/interrupted").json()["runs"]
        assert [x["name"] for x in run["completed"]] == ["write_file"] and [x["name"] for x in run["blocked"]] == ["run_command"]
        r = c.post("/api/session/c1/runs/r1/resume").json()
    assert r["blocked"] == ["run_command"]
    assert "Ya completado: write_file (a.txt)" in r["message"]
    assert "«delete» (d): comprobado, no llegó a cambiar nada" in r["message"]
    assert "«run_command»: no se puede saber si terminó" in r["message"] and "enviados.log" in r["message"]
    # aunque no haya pasos guardados, el mensaje enlaza el trabajo nuevo con el cortado
    vistas = []
    ev, _ = corre(bucle(ws, "r2", ("write_file", {"path": "a.txt", "content": "nuevo"}), ("run_command", {"x": "ORDEN"}),
                        approver=aprobador(False, vistas)), r["message"])
    assert "no se repite" in ev["result"] and len(vistas) == 1 and (ws / "enviados.log").read_text() == "ORDEN\n"


def test_los_pasos_guardados_y_el_diario_siguen_la_misma_ejecucion(tmp_path):
    from app.data import turn_log
    base, u = {"role": "system", "content": "b"}, {"role": "user", "content": "hola"}
    extra: dict = {}
    out = turn_log.open_turn(tmp_path, "c", "r1", [u], [base], [u], extra=extra)
    lp = SimpleNamespace(ctx=SimpleNamespace(extra=extra), engine=None, events=[], _edited=False, mutated=False, touched=[], tool_mode="native", run_id="r1")
    marcas = []
    extra[ej.KEY] = SimpleNamespace(seen=lambda: marcas.append(1))
    turn_log.of(lp).begin(lp, out)
    asyncio.run(turn_log.save(lp, [*out, {"role": "assistant", "content": "a"}]))
    assert marcas == [1]
    assert turn_log.offer(tmp_path, "c", "r1", "sigue")
    otro: dict = {}
    turn_log.open_turn(tmp_path, "c", "r2", [u, {"role": "user", "content": "sigue"}], [base], [u, {"role": "user", "content": "sigue"}], extra=otro)
    assert otro[ej.FROM] == "r1"


# ── comparación con el disco ─────────────────────────────────────────────────
def test_toda_herramienta_de_archivos_anuncia_su_cambio(ws):
    """Si una dejara de pasar por Workspace, «no anunció nada» se leería como «no empezó» y se repetiría."""
    vistas = set()
    for i, (n, (args, _bien)) in enumerate(ARCHIVOS.items()):
        base = ws.parent / f"w{i}"
        preparar(base)
        lp, items = bucle(base, "r"), []
        with fe.listening(items.append):
            lp.registry.call(NOMBRE.get(n, n), args, lp.ctx)
        assert items and fe.overall(items) == fe.DONE, n
        assert json.dumps(items)
        vistas.add(NOMBRE.get(n, n))
    assert vistas == ej.FILE_ACTIONS


def test_carpeta_desaparecida_no_cuenta_como_no_empezado(tmp_path):
    assert fe.verdict({"op": "write", "root": str(tmp_path / "no"), "path": "a", "before": None, "after": "sha:1"}) == fe.CONFLICT


def test_sin_nadie_escuchando_no_se_calcula_nada(tmp_path, monkeypatch):
    monkeypatch.setattr(fe, "signature", lambda p: pytest.fail("no debía calcular la huella"))
    Workspace(root=tmp_path, versions=False).write("a.txt", "x")
