"""Chat de un proyecto en modo agente: instrucciones y memoria del proyecto llegan al modelo, la memoria se escribe en el proyecto
y los archivos se crean DENTRO del proyecto; y en el chat normal los archivos dicen su ruta completa."""
from app.agent.loop import ModelReply
from test_agent_memoria_ruta import _cliente, _correr

PID = "proyecto-123456"


def test_proyecto_instrucciones_memoria_y_archivos(tmp_path, monkeypatch):
    llamadas = [ModelReply("", [{"name": "memory_write", "arguments": {"path": "x", "line": "El cliente del proyecto se llama Aritex"}}]),
                ModelReply("", [{"name": "write_file", "arguments": {"path": "index.html", "content": "<h1>hola</h1>"}}]),
                ModelReply("listo")]
    import app.routes.agent as _ar
    monkeypatch.setattr(_ar, "_stable_memory_gb", lambda request: 64)   # ventana grande: aquí se prueba qué llega, no el recorte por presupuesto (F8: el agente dimensiona con la memoria del hardware, como el chat)
    c, vistos = _cliente(tmp_path, monkeypatch, llamadas)
    with c:
        p = _correr(c, "crea la web", project_id=PID, project_name="Web", project_instructions="Responde siempre con tono formal")
        assert p["status"] == "done"
        texto = "\n".join(str(m.get("content")) for m in vistos[0])
        assert "PROYECTO ACTIVO: Web" in texto and "tono formal" in texto and "write_file" in texto
        from app.core import project_memory as pm
        assert "Aritex" in pm.read(PID)
        assert (tmp_path / "datos" / "projects" / PID / "files" / "index.html").read_text() == "<h1>hola</h1>"
        assert not (tmp_path / "ws" / "index.html").exists()
        r = c.put(f"/api/projects/{PID}/memory", json={"memory": "- dato editado a mano"}).json()
        assert c.get(f"/api/projects/{PID}/memory").json()["memory"].startswith("- dato editado")
        vistos.clear()
        _correr(c, "otra cosa", project_id=PID, project_name="Web")
        assert "dato editado a mano" in "\n".join(str(m.get("content")) for m in vistos[0])


def test_memoria_de_proyecto_no_se_cuela_en_otros(tmp_path, monkeypatch):
    c, vistos = _cliente(tmp_path, monkeypatch, [ModelReply("ok")])
    with c:
        from app.core import project_memory as pm
        pm.write(PID, "- secreto del proyecto")
        _correr(c, "hola")
        assert "secreto del proyecto" not in "\n".join(str(m.get("content")) for m in vistos[0])


def test_write_file_en_el_chat_normal_devuelve_ruta_completa_y_acepta_absoluta_dentro(tmp_path, monkeypatch):
    llamadas = [ModelReply("", [{"name": "write_file", "arguments": {"path": "index.html", "content": "<p>x</p>"}}]),
                ModelReply("", [{"name": "write_file", "arguments": {"path": str(tmp_path / "ws" / "b.html"), "content": "<p>y</p>"}}]),
                ModelReply("", [{"name": "write_file", "arguments": {"path": "/Users/otro/Downloads/c.html", "content": "z"}}]),
                ModelReply("listo")]
    import app.routes.agent as _ar
    monkeypatch.setattr(_ar, "_stable_memory_gb", lambda request: 64)   # ventana grande, como el test anterior: aquí se prueba qué
    # devuelve write_file, no la compactación (con NEW-118 los resultados de escritura ya no se vacían y la ventana mínima resumía)
    c, vistos = _cliente(tmp_path, monkeypatch, llamadas)
    with c:
        _correr(c, "crea")
        assert (tmp_path / "ws" / "index.html").exists() and (tmp_path / "ws" / "b.html").exists()
        todo = "\n".join(str(m.get("content")) for v in vistos for m in v)
        assert "Ruta completa" in todo and "FUERA de la carpeta de trabajo" in todo
        assert "Tu carpeta de trabajo es:" in "\n".join(str(m["content"]) for m in vistos[0] if m["role"] == "system")


def test_el_trabajo_publica_texto_en_vivo_y_la_herramienta_en_curso(tmp_path, monkeypatch):
    """Lo que ve la pantalla mientras trabaja: assistant_delta con el texto según se genera y tool_start con la acción real."""
    import app.routes.agent as ar
    from app.agent import capabilities as caps_mod
    (tmp_path / "ws").mkdir()
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    turnos = iter([ModelReply("", [{"name": "write_file", "arguments": {"path": "a.txt", "content": "x"}}]), ModelReply("Hecho, ya está.")])

    def fabrica(base, model, **k):
        async def chat(messages, opts):
            r = next(turnos)
            cb = opts.get("on_delta")
            if cb and r.content:
                for trozo in ("Hecho, ", "ya ", "está."):
                    cb(trozo)
            return r
        return chat
    monkeypatch.setattr(ar, "make_chat", fabrica)

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    ar._METERS.clear()
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        p = _correr(c, "crea a.txt")
        tipos = [e["type"] for e in p["events"]]
        assert "tool_start" in tipos and tipos.index("tool_start") < tipos.index("tool")
        assert [e["text"] for e in p["events"] if e["type"] == "assistant_delta"] == ["Hecho, ", "ya ", "está."]
        ini = next(e for e in p["events"] if e["type"] == "tool_start")
        assert ini["name"] == "write_file" and ini["target"] == "a.txt"
        out = [e for e in p["events"] if e["type"] == "output_created"]
        assert out and out[0]["path"] == "a.txt"
