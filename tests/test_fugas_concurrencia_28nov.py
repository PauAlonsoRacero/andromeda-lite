"""Fugas de recursos y carreras (28 nov). En macOS (256 descriptores por proceso) la batería daba «Too many open files».

Cada prueba reproduce un fallo concreto: falla sin el arreglo y pasa con él."""
import asyncio
import gc
import os
import sys
import threading
import time
from pathlib import Path

import pytest

_PROC = Path("/proc/self/fd")
_solo_linux = pytest.mark.skipif(not _PROC.exists(), reason="cuenta descriptores con /proc/self/fd")


def _abiertos_bajo(raiz: Path) -> list[str]:
    raiz = str(raiz.resolve())
    out = []
    for n in os.listdir(_PROC):
        try:
            t = os.readlink(_PROC / n)
        except OSError:
            continue
        if t.startswith(raiz):
            out.append(t)
    return out


# ── R1: el apagado de la app no cerraba memory.db (3 descriptores por arranque) ──────────────────────
@_solo_linux
def test_apagar_la_app_cierra_las_bases_que_abrio(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    from app.routes import agent as ar
    with TestClient(create_app()) as c:
        c.get("/api/health")
        ar._summary_store()                               # resúmenes de conversación (summaries.db)
        assert any(p.endswith("memory.db") for p in _abiertos_bajo(tmp_path))
    gc.collect()
    assert _abiertos_bajo(tmp_path) == []


# ── R2: VersionStore — leer mientras otro hilo cierra la conexión (store_for expulsa almacenes viejos) ──
_CARRERA = r"""
import sys, threading, time
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from app.core.version_store import VersionStore
tmp = Path(sys.argv[1]); root = tmp / "ws"; root.mkdir()
st = VersionStore(root, tmp / "v")
for i in range(40):
    cp = st.begin("c", str(i), "x"); st.write(cp, f"f{i}.txt", b"hola")
parar, errores = threading.Event(), []
def cerrar():
    while not parar.is_set():
        st.close()
h = threading.Thread(target=cerrar); h.start()
fin = time.monotonic() + 1.5
while time.monotonic() < fin and not errores:
    try:
        st.checkpoints(); st.changes(cp); st.reviews(cp); st.history("f1.txt")
    except Exception as exc:
        errores.append(repr(exc))
parar.set(); h.join(); st.close()
print(errores[:1]); sys.exit(1 if errores else 0)
"""


def test_leer_versiones_mientras_otro_hilo_cierra_la_conexion(tmp_path):
    """Sin cerrojo en las lecturas, cerrar la conexión desde otro hilo (lo hace store_for al expulsar almacenes) daba
    «Cannot operate on a closed database» o directamente un segfault de sqlite3: por eso corre en un proceso aparte."""
    import subprocess
    backend = str(Path(__file__).resolve().parents[1] / "backend")
    env = {"PATH": os.environ.get("PATH", ""), "ANDROMEDA_DATA_DIR": str(tmp_path / "datos"), "HOME": str(tmp_path),
           "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
    r = subprocess.run([sys.executable, "-c", _CARRERA, str(tmp_path), backend], capture_output=True, text=True,  # nosec B603
                       timeout=60, env=env)
    assert r.returncode == 0, f"código {r.returncode}: {r.stdout[-300:]} {r.stderr[-300:]}"


def test_dos_hilos_que_reabren_a_la_vez_no_dejan_conexiones_huerfanas(tmp_path, monkeypatch):
    from app.core import db as dbmod
    from app.core import version_store as vs
    root = tmp_path / "ws"
    root.mkdir()
    st = vs.VersionStore(root, tmp_path / "v")
    st.close()
    abiertas = []
    real = dbmod.open_db

    def lenta(*a, **k):
        time.sleep(0.05)                                  # ensancha la ventana entre «¿hay conexión?» y asignarla
        c = real(*a, **k)
        abiertas.append(c)
        return c
    monkeypatch.setattr(vs, "open_db", lenta)
    hs = [threading.Thread(target=st.checkpoints) for _ in range(4)]
    for h in hs:
        h.start()
    for h in hs:
        h.join()
    st.close()
    assert len(abiertas) == 1, f"{len(abiertas)} conexiones abiertas para un solo almacén"
    for c in abiertas:
        c.close()


# ── R3: comandos en segundo plano: la tubería de salida nunca se cerraba y el proceso quedaba zombi ──────
@pytest.mark.skipif(sys.platform == "win32", reason="procesos POSIX")
def test_comando_en_segundo_plano_terminado_cierra_su_tuberia_y_se_recoge(tmp_path):
    from app.agent import background
    try:
        p = background.start([sys.executable, "-c", "print('fin')"], tmp_path)
        fin = time.monotonic() + 10
        while time.monotonic() < fin and not (p.proc.stdout.closed and p.proc.returncode is not None):
            time.sleep(0.02)
        assert p.proc.stdout.closed, "la tubería de salida del proceso terminado sigue abierta"
        assert p.proc.returncode == 0, "el proceso terminado no se recogió (zombi)"
        assert "fin" in background.tail(p)
    finally:
        background.stop_all()


@pytest.mark.skipif(sys.platform == "win32", reason="procesos POSIX")
def test_los_comandos_terminados_no_se_acumulan_sin_limite(tmp_path, monkeypatch):
    from app.agent import background
    monkeypatch.setattr(background, "MAX_DONE", 3)
    try:
        for _ in range(8):
            p = background.start([sys.executable, "-c", "pass"], tmp_path)
            p.proc.wait(10)
            fin = time.monotonic() + 5
            while time.monotonic() < fin and not p.proc.stdout.closed:
                time.sleep(0.02)
        assert len(background.listing()) <= 4
    finally:
        background.stop_all()


# ── R4: el gancho post_turn se lanzaba con create_task sin referencia (el GC puede destruirlo a medias) ──
def test_post_turn_se_lanza_con_referencia_fuerte(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.tools import ToolContext, default_registry
    from app.core import background as bgt
    from app.core import hooks
    from app.core.workspace import Workspace
    root = tmp_path / "ws"
    root.mkdir()
    suelta = asyncio.Event
    estado = {}

    async def run_lento(event, **kw):
        if event == "post_turn":
            estado["ev"] = estado.get("ev") or suelta()
            await estado["ev"].wait()
            estado["hecho"] = True
        return hooks.HookOutcome() if hasattr(hooks, "HookOutcome") else None
    monkeypatch.setattr(hooks.ENGINE, "run", run_lento)

    async def chat(messages, opts):
        return ModelReply("Listo.")

    async def main():
        antes = bgt.pending()
        loop = AgentLoop(default_registry(), chat, ToolContext(Workspace(root=root.resolve(), versions=False)))
        await loop.run([{"role": "user", "content": "hola"}])
        vivas = bgt.pending() - antes
        await asyncio.sleep(0)
        estado.setdefault("ev", suelta()).set()
        for _ in range(20):
            await asyncio.sleep(0)
        return vivas
    assert asyncio.run(main()) >= 1, "post_turn no queda registrado: el recolector puede destruir la tarea"
    assert estado.get("hecho")


# ── R5: cliente HTTP de embeddings compartido entre bucles/hilos sin cerrojo ─────────────────────────────
def test_embeddings_un_cliente_por_bucle_aunque_otro_hilo_use_el_suyo():
    from app.memory import embeddings

    async def principal():
        a = embeddings._http()
        h = threading.Thread(target=lambda: asyncio.run(_otro()))
        h.start()
        h.join()
        return a is embeddings._http()

    async def _otro():
        embeddings._http()
    assert asyncio.run(principal()), "el hilo con su propio bucle sustituyó el cliente del bucle principal (y lo dejó abierto)"


# ── R6: «Investigar»: las ejecuciones terminadas se quedaban en memoria para siempre ───────────────────
def test_investigaciones_terminadas_salen_de_memoria(monkeypatch):
    from app.routes import research as rr
    monkeypatch.setattr(rr, "_RUNS", {})
    monkeypatch.setattr(rr, "_TASKS", {})

    class _DR:
        async def run(self):
            await asyncio.sleep(0)

    async def main():
        for i in range(5):
            rr._start(f"{i:012x}", _DR())
        await asyncio.gather(*list(rr._TASKS.values()))
        await asyncio.sleep(0)
    asyncio.run(main())
    assert rr._RUNS == {} and rr._TASKS == {}


# ── R7: banco de Code: si la comprobación de una tarea fallaba, su almacén de versiones quedaba abierto ─────
def test_banco_code_cierra_el_almacen_aunque_falle_la_comprobacion(tmp_path, monkeypatch):
    import json
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    from app.core.version_store import VersionStore
    from eval import code_bench as cb
    cerrados = []
    real_close = VersionStore.close
    monkeypatch.setattr(VersionStore, "close", lambda self: (cerrados.append(self), real_close(self))[1])

    def rota(*a, **k):
        raise RuntimeError("comprobación rota")
    monkeypatch.setattr(cb, "comprobar", rota)
    t = json.loads((Path(__file__).resolve().parents[1] / "eval" / "code_bench_tasks.json").read_text(encoding="utf-8"))
    t = (t.get("tareas", t) if isinstance(t, dict) else t)[0]
    with pytest.raises(RuntimeError):
        asyncio.run(cb.ejecutar_tarea(t, cb.proveedor_oraculo(t)))
    assert cerrados, "el almacén de versiones de la tarea quedó abierto"


def test_tope_de_segundo_plano_sin_carrera_entre_arranques(monkeypatch):
    """Dos arranques simultáneos no pueden pasar ambos la comprobación de MAX_BG."""
    import threading
    from app.agent import background as bg
    from app.agent.tools import ToolError
    monkeypatch.setattr(bg, "MAX_BG", 1)
    monkeypatch.setattr(bg, "_procs", {})
    monkeypatch.setattr(bg, "_reserved", 0)
    barrera, dentro = threading.Barrier(2, timeout=5), threading.Event()

    def lento(*a, **k):
        dentro.set()
        barrera.wait()
        return "ok"
    monkeypatch.setattr(bg, "_start", lento)
    res = []

    def uno():
        try:
            res.append(bg.start(["true"], "."))
        except ToolError:
            res.append("tope")
            barrera.wait()
    hs = [threading.Thread(target=uno) for _ in range(2)]
    for h in hs:
        h.start()
    for h in hs:
        h.join(5)
    assert sorted(res) == ["ok", "tope"] and bg._reserved == 0


def test_avisos_del_turno_sobreviven_al_recorte_de_instrucciones():
    """Con poco contexto se recortaba el FINAL del sistema y se perdía «HECHO: se ha olvidado…»."""
    from types import SimpleNamespace
    from app.agent.loop import AgentLoop
    loop = AgentLoop.__new__(AgentLoop)
    loop.num_ctx = 2000
    loop.meter = SimpleNamespace(estimate=lambda t: len(t) // 4)
    base = "regla larga. " * 400
    aviso = "HECHO: se ha olvidado de la memoria de Andromeda: el color azul."
    b, resto = loop._instructions_fit([{"content": base}, {"content": aviso}], None)      # N1: base y avisos ya no se fusionan
    assert resto == aviso and len(b) // 4 <= int(2000 * 0.15)
    assert loop._instructions_fit([{"content": "corto"}, {"content": aviso}], None) == ("corto", aviso)
