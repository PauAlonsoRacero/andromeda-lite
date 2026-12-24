"""NEW-21 — Conversar por voz mientras una tarea trabaja (agent/voice_intents.py + POST /api/voice/intent).

Sin audio ni modelo reales: el texto «dictado» llega ya transcrito (lo que devuelve /api/voice/transcribe) y el trabajo es el bucle REAL
del agente (`AgentLoop` dentro de `JobManager`, con el buzón P76 real) con un modelo guionizado que se detiene en puntos controlados.
"""
import asyncio
import logging

import httpx
import pytest

from app.agent import voice_intents as vi

SECRETO = "mi cuenta es 1234 y vivo en la calle Falsa"


@pytest.mark.parametrize("texto,activo,esperado", [
    ("para", True, "stop_speech"), ("Stop!", True, "stop_speech"), ("calla", True, "stop_speech"), ("停", True, "stop_speech"),
    ("cancela la tarea", True, "cancel_task"), ("cancel the task", True, "cancel_task"), ("Aufgabe abbrechen", True, "cancel_task"),
    ("para la tarea", True, "cancel_task"), ("取消任务", True, "cancel_task"),
    ("¿cómo vas?", True, "progress"), ("status", True, "progress"), ("où en es-tu ?", True, "progress"),
    ("en vez de PDF usa Markdown", True, "redirect_task"), ("instead use CSV", True, "redirect_task"),
    ("¿qué archivo es el más grande?", True, "aside"), ("hola qué tal", True, "unclear"),
    ("resume nota.txt", False, "new_task"), ("", True, "unclear")])
def test_intenciones_separadas(texto, activo, esperado):
    assert vi.classify(texto, active=activo)["intent"] == esperado


def test_parar_la_voz_nunca_es_cancelar():
    for t in ("para", "stop", "basta", "silencio", "arrête", "stopp", "prou"):
        assert vi.classify(t, active=True)["intent"] == "stop_speech"


class Guion:
    """Modelo guionizado: 1) lee nota.txt 2) espera la puerta y lista 3) responde según el objetivo vigente."""

    def __init__(self):
        self.puerta = asyncio.Event()
        self.n = 0
        self.vistos = []

    async def __call__(self, messages, opts):
        from app.agent.loop import ModelReply
        self.n += 1
        self.vistos.append([m.get("content", "") for m in messages if m.get("role") == "user"])
        if self.n == 1:
            return ModelReply("", [{"name": "read_file", "arguments": {"path": "nota.txt"}}])
        if self.n == 2:
            await self.puerta.wait()
            return ModelReply("", [{"name": "list_dir", "arguments": {"path": "."}}])
        objetivo = any("[Nuevo objetivo del usuario]" in u and "MAYUSCULAS" in u for u in self.vistos[-1])
        return ModelReply("RESULTADO EN MAYUSCULAS" if objetivo else "resultado en minusculas")


def _arranca(jm, ws, guion):
    from app.agent.loop import AgentLoop
    from app.agent.registry import build_registry
    from app.agent.tools import ToolContext
    from app.core.runs.mailbox_registry import mailbox_for
    from app.core.workspace import Workspace

    def factory(job):
        job.meta.update({"task": "resume nota.txt", "incognito": True})
        loop = AgentLoop(build_registry(), guion, ToolContext(Workspace(ws)), mode="act", on_event=job.events.append, cancel=job.cancel,
                         run_id=job.id, mailbox=mailbox_for(job.id, incognito=True))
        return loop.run([{"role": "user", "content": "resume nota.txt"}])
    return jm.start(factory)


async def _espera(cond, t=5.0):
    for _ in range(int(t / 0.01)):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("no llegó a tiempo")


def test_tarea_por_voz_parar_narracion_corregir_y_resultado_unico(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "nota.txt").write_text("hola", encoding="utf-8")
    from app import create_app
    from app.agent.jobs import JobManager
    app = create_app()
    jm = app.state.agent_jobs = JobManager()
    caplog.set_level(logging.DEBUG)

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as cl:
            post = lambda b: cl.post("/api/voice/intent", json=b)                      # noqa: E731
            # 1) iniciar por voz: sin tareas en marcha, lo dictado es una tarea nueva (el cliente la lanza como siempre)
            r = await post({"text": "resume nota.txt"})
            assert r.json()["intent"] == "new_task" and r.json()["text"] == "resume nota.txt"
            g = Guion()
            job = _arranca(jm, ws, g)
            await _espera(lambda: g.n == 2)
            # 2) parar la narración: el trabajo sigue
            r = await post({"text": "para"})
            assert r.json()["action"] == "stop_speech" and r.json()["job_untouched"]
            assert job.status == "running" and not job.cancel.is_set()
            # 3) progreso real, sin modelo
            p = (await post({"text": "¿cómo vas?"})).json()["progress"]
            assert p["run_id"] == job.id and p["status"] == "running" and p["tools_done"] == 1 and p["last_tool"] == "read_file"
            # 4) cambiar una condición: se encola y se aplica en el siguiente punto seguro
            r = await post({"text": "en vez de minusculas usa MAYUSCULAS", "id": "voz-1"})
            assert r.json()["action"] == "redirect_task" and r.json()["applies"] == "next_safe_point" and r.json()["reauthorize"]
            again = await post({"text": "en vez de minusculas usa MAYUSCULAS", "id": "voz-1"})           # duplicado: mismo mensaje
            assert again.json()["message_id"] == r.json()["message_id"]
            # mensaje dictado privado: tampoco se registra
            await post({"text": SECRETO, "run_id": job.id})
            g.puerta.set()
            await asyncio.wait_for(job.task, 5)
            assert job.status == "done" and job.result["text"] == "RESULTADO EN MAYUSCULAS"
            finales = [e for e in job.events if e.get("type") == "assistant" and not e.get("tool_calls")]
            assert len([e for e in finales if "RESULTADO" in str(e.get("content") or e.get("text") or "")]) <= 1
            # 5) redirección tardía: el trabajo ya terminó → no se aplica nada ni hay un segundo resultado
            r = await post({"text": "en vez de eso usa azul", "run_id": job.id})
            assert r.status_code == 409 and r.json()["error_key"] == "err.voice_run_finished"
            assert job.result["text"] == "RESULTADO EN MAYUSCULAS"
    asyncio.run(go())
    assert SECRETO not in caplog.text and "MAYUSCULAS" not in caplog.text


def test_dos_tareas_cancelacion_explicita_y_perdida_de_microfono(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "nota.txt").write_text("hola", encoding="utf-8")
    from app import create_app
    from app.agent.jobs import JobManager
    app = create_app()
    jm = app.state.agent_jobs = JobManager()

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as cl:
            post = lambda b: cl.post("/api/voice/intent", json=b)                      # noqa: E731
            assert (await post({"text": "cancela la tarea"})).json()["error_key"] == "err.voice_no_active_run"
            g1, g2 = Guion(), Guion()
            j1, j2 = _arranca(jm, ws, g1), _arranca(jm, ws, g2)
            await _espera(lambda: g1.n == 2 and g2.n == 2)
            # pérdida de micrófono: no llegó texto → error claro y ningún trabajo cambia
            r = await post({"text": ""})
            assert r.status_code == 400 and r.json()["error_key"] == "err.voice_empty"
            assert j1.status == j2.status == "running"
            # dos tareas y sin run: no se adivina
            r = await post({"text": "cancela la tarea"})
            assert r.status_code == 409 and r.json()["error_key"] == "err.voice_run_ambiguous" and len(r.json()["runs"]) == 2
            # «para» con dos tareas: solo la voz
            assert (await post({"text": "para"})).json()["action"] == "stop_speech"
            # cancelación explícita del run correcto
            r = await post({"text": "cancela la tarea", "run_id": j1.id})
            assert r.json()["action"] == "cancel_task" and r.json()["cancelled"] and r.json()["run_id"] == j1.id
            g1.puerta.set()
            await asyncio.wait_for(j1.task, 5)
            assert j1.status == "cancelled" and j2.status == "running" and not j2.cancel.is_set()
            assert (await post({"text": "status", "run_id": "noexiste"})).status_code == 404
            g2.puerta.set()
            await asyncio.wait_for(j2.task, 5)
            assert j2.status == "done"
    asyncio.run(go())


def test_cuota_por_run(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    from app import create_app
    from app.agent.jobs import Job, JobManager
    app = create_app()
    jm = app.state.agent_jobs = JobManager()
    j = Job(id="j1")
    jm._jobs["j1"] = j
    j.meta["voice_intents"] = vi.MAX_PER_RUN

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as cl:
            r = await cl.post("/api/voice/intent", json={"text": "cancela la tarea", "run_id": "j1"})
            assert r.status_code == 429 and r.json()["error_key"] == "err.voice_quota"
            assert (await cl.post("/api/voice/intent", json={"text": "para", "run_id": "j1"})).status_code == 200   # parar la voz, siempre
    asyncio.run(go())
    assert not j.cancel.is_set()


def test_audio_temporal_se_borra_aunque_falle(tmp_path):
    from app.media import voice as v

    class Falla:
        name = "falso"

        def transcribe(self, p, lang):
            raise v.VoiceError("micrófono perdido a mitad")
    with pytest.raises(v.VoiceError):
        v.transcribe_bytes(Falla(), b"\x1aE\xdf\xa3 audio cortado", "es", tmp_path / "tmp")
    assert list((tmp_path / "tmp").iterdir()) == []


def test_logica_del_cliente_y_textos(tmp_path):
    import json
    import re
    import shutil
    import subprocess
    from pathlib import Path
    raiz = Path(__file__).resolve().parents[1]
    src = (raiz / "backend/app/routes/voice.py").read_text(encoding="utf-8")
    claves = {"err." + k for k in re.findall(r'_verr\(\d+, "(voice_[a-z_]+)"', src)}
    claves |= set(re.findall(r"'(vi\.[a-z_]+)'", (raiz / "frontend/src/services/voiceIntent.js").read_text(encoding="utf-8")))
    assert len(claves) >= 8
    for lang in ("es", "en", "ca", "fr", "de", "zh"):
        txt = (raiz / f"frontend/src/i18n/{lang}.js").read_text(encoding="utf-8")
        for k in claves:
            assert f"'{k}'" in txt, (lang, k)
    if shutil.which("node") is None:
        pytest.skip("sin node")
    js = ("import('./src/services/voiceIntent.js').then(m => console.log(JSON.stringify(["
          "m.voiceAction({action:'stop_speech'}), m.voiceAction({action:'cancel_task', cancelled:true}),"
          "m.voiceAction({action:'redirect_task'}), m.voiceAction({action:'new_task', text:'x'}),"
          "m.voiceAction({action:'aside', text:'q?'}), m.voiceAction({action:'progress', progress:{status:'running', tools_done:2}})])))")
    r = subprocess.run(["node", "--input-type=module", "-e", js], cwd=raiz / "frontend", capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    a = json.loads(r.stdout)
    assert a[0] == {"stopSpeech": True, "notice": "vi.speech_stopped"}
    assert a[1]["notice"] == "vi.cancelled" and not a[1].get("stopSpeech")
    assert a[2]["notice"] == "vi.redirected" and a[3] == {"send": "x"} and a[4] == {"aside": "q?"}
    assert a[5]["notice"] == "vi.progress" and a[5]["args"] == {"status": "running", "n": 2}
