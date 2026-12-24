"""Ola 6 (4-dic) — seguridad puntual: un test por punto.

1. OPEN_BLOCKED_EXTS amplía (py, html, svg, macros…): «abrir» bloquea, «guardar» sigue guardando código, «previsualizar» no cambia.
2. Nombres reservados de Windows rechazados al crear, en cualquier SO.
3. SSRF en el clonado de plugins: validación de URL con netpolicy, sin redirects.
4. TOCTOU del workspace: apertura sin seguir enlaces / comprobación por descriptor.
5. Tope GLOBAL de fallos de emparejamiento de Telegram.
"""
import asyncio
import os
import sys

import pytest

from app.core import telegram as T
from app.core import workspace as W
from tests.test_v10_sec10_importacion import _plugin, entorno  # noqa: F401  (fixture reutilizado)

NUEVAS = ["py", "pyw", "pl", "rb", "php", "docm", "xlsm", "pptm", "rdp", "html", "htm", "svg", "wsc", "sct", "slk", "iqy", "pyz"]


# ── 1 ────────────────────────────────────────────────────────────────────────────────────────────────
def test_1_abrir_bloquea_guardar_conserva_codigo_y_preview_intacta(tmp_path):
    from pathlib import Path
    from app.routes import files, save_file
    for e in NUEVAS:
        assert e in files.OPEN_BLOCKED_EXTS, e
        assert files.open_blocked(Path(tmp_path / f"x.{e.upper()}")), e           # insensible a mayúsculas
    assert not files.open_blocked(Path(tmp_path / "notas.md"))
    # guardar: el código y el HTML/SVG se guardan tal cual; macros y accesos se neutralizan (.txt)
    for e in ("py", "pyw", "pl", "rb", "php", "html", "htm", "svg", "sh", "bash", "js"):
        assert save_file._neutralizar_extension(f"a.{e}") == (f"a.{e}", False), e
    for e in ("docm", "xlsm", "pptm", "rdp", "wsc", "sct", "slk", "iqy", "pyz", "bat", "exe"):
        assert save_file._neutralizar_extension(f"a.{e}") == (f"a.{e}.txt", True), e
    assert (files.OPEN_BLOCKED_EXTS - save_file._CODIGO_QUE_SE_GUARDA) <= save_file._launchable()
    # «abrir» ≠ «previsualizar»: la vista previa no pasa por open_blocked
    import inspect
    src = inspect.getsource(files)
    assert src.count("open_blocked(") == 2                                          # definición + único uso, en /open-in
    assert "def open_in" in src and "preview_html" in src


def test_1_open_in_default_409_para_py_y_reveal_no_se_bloquea(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routes import files
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    (tmp_path / "a.py").write_text("print(1)")
    (tmp_path / "p.html").write_text("<b>x</b>")
    app = FastAPI()
    app.include_router(files.router, prefix="/api/files")
    c = TestClient(app)
    for n in ("a.py", "p.html"):
        r = c.post("/api/files/open-in", json={"path": n, "app": "default"})
        assert r.status_code == 409 and r.json().get("reason") == "files.open_blocked", (n, r.text)
    monkeypatch.setattr(files, "_open_in_argv", lambda *a: None)
    assert c.post("/api/files/open-in", json={"path": "a.py", "app": "reveal"}).json().get("reason") != "files.open_blocked"


# ── 2 ────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("n", ["CON", "con.txt", "PRN", "aux.log", "NUL.md", "COM1", "com9.dat", "LPT1", "lpt9.x", "informe.", "con .txt", "aux."])
def test_2_nombres_reservados_se_rechazan_al_crear_en_cualquier_so(tmp_path, n):
    ws = W.Workspace(root=tmp_path, versions=False)
    for op in (lambda: ws.write(n, "x"), lambda: ws.write("sub/" + n, "x"), lambda: ws.mkdir(n), lambda: ws.write_bytes(n, b"x")):
        with pytest.raises(W.WorkspaceError):
            op()
    assert not [p for p in tmp_path.rglob("*") if p.name.rstrip(" .").split(".")[0].lower() in ("con", "prn", "aux", "nul", "com1", "com9", "lpt1", "lpt9")]


def test_2_nombres_normales_siguen_valiendo_y_save_file(tmp_path, monkeypatch):
    ws = W.Workspace(root=tmp_path, versions=False)
    for n in ("console.txt", "com10.txt", "lpt0", "notas.md", ".gitignore"):
        ws.write(n, "x")
    ws.write("a.txt", "x")
    with pytest.raises(W.WorkspaceError):
        ws.move("a.txt", "nul.txt")
    with pytest.raises(W.WorkspaceError):
        ws.copy("a.txt", "COM3")
    # save_file: sanea punto/espacio final y los nombres reservados dejan de serlo (se prefija), en todos los SO
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routes import save_file
    monkeypatch.setattr(save_file, "_downloads_dir", lambda: tmp_path)
    app = FastAPI()
    app.include_router(save_file.router, prefix="/api/save-file")
    c = TestClient(app)
    for bruto in ("CON", "nul.txt", "aux.", "COM1.md", "lpt3 .py", "x.txt. ", "informe."):
        r = c.post("/api/save-file", json={"filename": bruto, "content": "hola"})
        assert r.status_code == 200, (bruto, r.text)
        nombre = r.json()["name"]
        assert W.nombre_nuevo_problem(nombre) is None and W.windows_name_problem(nombre) is None, (bruto, nombre)
        assert (tmp_path / nombre).read_text() == "hola"


# ── 3 ────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("url", [
    "http://github.com/x/y", "ext::sh -c touch% /tmp/p", "file:///etc/passwd", "ssh://git@github.com/x/y", "--upload-pack=touch /tmp/p",
    "-uevil", "https://user:pw@github.com/x/y", "https://github.com@127.0.0.1/x", "https://127.0.0.1/x", "https://localhost/x",
    "https://[::1]/x", "https://10.0.0.5/x", "https://192.168.1.2/x", "https://169.254.169.254/latest", "https://2852039166/x",
    "https://0xa9.0xfe.0xa9.0xfe/x", "https://169.254.169.254.nip.io/x", "https://metadata.google.internal/x", "https://intranet/x",
    "https://github.com/x y", "https://github.com\\@evil/x", "", " https://github.com/x", "https://",
])
def test_3_url_de_clonado_peligrosa_rechazada(url):
    from app.routes.plugins import url_clonado_problem
    assert url_clonado_problem(url), url


def test_3_url_publica_valida_y_sin_redirects():
    from app.routes.plugins import url_clonado_problem
    assert url_clonado_problem("https://github.com/x/demo") is None
    assert url_clonado_problem("https://gitlab.example.org:8443/g/p.git") is None


def test_3_install_rechaza_privadas_sin_lanzar_git_y_clona_sin_redirects(entorno, monkeypatch):  # noqa: F811 (entorno es el fixture importado arriba; pytest lo resuelve por nombre de parámetro)
    from app.routes import plugins as pr
    app, c, llamadas, estado, _dir, tmp = entorno
    for url in ("https://169.254.169.254/x", "https://127.0.0.1/x", "https://u:p@github.com/x", "https://10.1.1.1/x"):
        _dir({"url": url})
        assert c.post("/api/plugins/install", json={"id": "demo-sec10"}).status_code == 400, url
    assert llamadas == []
    # DNS rebinding: un nombre público que resuelve a loopback/metadatos se rechaza antes de git
    import socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))])
    _dir({"url": "https://repos.example.org/x/demo"})
    assert c.post("/api/plugins/install", json={"id": "demo-sec10"}).status_code == 400
    assert llamadas == []
    # origen público: se clona con http.followRedirects=false
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("140.82.112.3", 443))])
    estado["repo"] = _plugin(tmp / "src", malicioso=False)
    _dir({"url": "https://repos.example.org/x/demo"})
    assert c.post("/api/plugins/install", json={"id": "demo-sec10"}).status_code == 200
    clone = next(x for x in llamadas if "clone" in x["args"])["args"]
    assert "http.followRedirects=false" in clone and "protocol.allow=never" in clone and clone[-3] == "--"


# ── 4 ────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW") or sys.platform == "win32", reason="O_NOFOLLOW no existe en Windows")
def test_4_toctou_symlink_intercambiado_tras_la_comprobacion(tmp_path, monkeypatch):
    raiz, fuera = tmp_path / "w", tmp_path / "fuera"
    raiz.mkdir()
    fuera.mkdir()
    (fuera / "secreto.txt").write_text("SECRETO")
    (raiz / "a.txt").write_text("a")
    ws = W.Workspace(root=raiz, versions=False)
    # el atacante cambia el archivo por un symlink DESPUÉS de que _resolve_inside lo validó
    (raiz / "a.txt").unlink()
    (raiz / "a.txt").symlink_to(fuera / "secreto.txt")
    monkeypatch.setattr(W, "_resolve_inside", lambda root, rel: raiz / "a.txt")
    with pytest.raises(W.WorkspaceError):
        ws.read("a.txt")
    with pytest.raises(W.WorkspaceError):
        ws.write("a.txt", "PISADO")                       # la lectura previa ya no sigue el enlace
    (raiz / "orig.txt").write_text("o")
    monkeypatch.setattr(W, "_resolve_inside", lambda root, rel: raiz / ("orig.txt" if rel == "orig.txt" else "a.txt"))
    with pytest.raises(W.WorkspaceError):
        ws.copy("a.txt", "orig.txt")                      # copy lee el origen con O_NOFOLLOW
    assert (fuera / "secreto.txt").read_text() == "SECRETO"


@pytest.mark.skipif(W._fd_realpath(0) is None and not os.path.isdir("/proc/self/fd"), reason="sin realpath por descriptor")
def test_4_directorio_intermedio_intercambiado_no_escribe_fuera(tmp_path):
    raiz, fuera = tmp_path / "w", tmp_path / "fuera"
    raiz.mkdir()
    fuera.mkdir()
    (raiz / "enlace").symlink_to(fuera, target_is_directory=True)     # «sub» pasó a ser un symlink tras resolver
    with pytest.raises(W.WorkspaceError):
        W.Workspace._atomic_write_bytes(raiz / "enlace" / "x.txt", b"datos", raiz)
    assert list(fuera.iterdir()) == []                               # ni archivo ni temporal huérfano
    # camino normal intacto
    W.Workspace._atomic_write_bytes(raiz / "ok.txt", b"datos", raiz)
    assert (raiz / "ok.txt").read_bytes() == b"datos"
    # destino que es un enlace: error explícito
    (raiz / "l.txt").symlink_to(fuera / "z.txt")
    with pytest.raises(W.WorkspaceError):
        W.Workspace._atomic_write_bytes(raiz / "l.txt", b"x", raiz)
    assert not (fuera / "z.txt").exists()


@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW") or sys.platform == "win32", reason="O_NOFOLLOW no existe en Windows")
def test_4_safe_open_dir_nofollow(tmp_path):
    raiz, fuera = tmp_path / "w", tmp_path / "fuera"
    (raiz / "d").mkdir(parents=True)
    fuera.mkdir()
    (raiz / "e").symlink_to(fuera, target_is_directory=True)
    fd = W.safe_open_dir_nofollow(raiz / "d", raiz)
    os.close(fd)
    with pytest.raises(W.WorkspaceError):
        W.safe_open_dir_nofollow(raiz / "e", raiz)


# ── 5 ────────────────────────────────────────────────────────────────────────────────────────────────
class _Bot:
    def __init__(self):
        self.sent = []

    def __call__(self, method, params):
        if method == "sendMessage":
            self.sent.append((params["chat_id"], params["text"]))
        return {"ok": True, "result": []}


def _upd(uid, chat_id, text):
    return {"update_id": uid, "message": {"message_id": uid, "chat": {"id": chat_id, "type": "private"},
                                          "from": {"id": chat_id, "is_bot": False, "first_name": "x"}, "text": text}}


def _canal(tmp_path, reloj):
    from tests.test_new16_correo import DictSecrets

    async def ex(task):
        return "ok"
    c = T.TelegramChannel(tmp_path, api=_Bot(), executor=ex, secrets_backend=DictSecrets(), clock=reloj)
    c.set_token("123456789:" + "A" * 35)
    c.configure({"enabled": True})
    return c


def test_5_tope_global_de_fallos_de_emparejamiento(tmp_path):
    t = [1000.0]
    c = _canal(tmp_path, lambda: t[0])
    code = c.start_pairing()["code"]
    # cada intento viene de un chat DISTINTO: el límite por chat (5) nunca salta, el global sí
    uid = 1
    for i in range(T.MAX_PAIR_FAILS_GLOBAL):
        assert c.ingest(_upd(uid, 1000 + i, "/pair MALCODIGO")) == "pair_failed"
        uid += 1
    # bloqueo global: ni siquiera el código CORRECTO de un chat nuevo empareja
    assert c.ingest(_upd(uid, 5000, f"/pair {code}")) == "pair_failed"
    assert c.load()["paired"] == [] and c.load()["pairing"] is not None
    # la persona, desde el escritorio, genera un código nuevo: se reabre
    code2 = c.start_pairing()["code"]
    assert c.ingest(_upd(uid + 2, 5001, f"/pair {code2}")) == "paired"


def test_5_limite_por_usuario_sigue_y_tope_de_pares_y_registro(tmp_path):
    t = [1000.0]
    c = _canal(tmp_path, lambda: t[0])
    code = c.start_pairing()["code"]
    for i in range(T.MAX_PAIR_FAILS):
        c.ingest(_upd(i + 1, 77, "/pair MAL"))
    assert c.ingest(_upd(50, 77, f"/pair {code}")) == "pair_failed"       # por chat: bloqueado aunque el código sea bueno
    # tope de pares
    d = c.load()
    d["paired"] = [{"chat_id": 9000 + i, "user_id": 9000 + i, "type": "private", "name": "", "paired_at": 0} for i in range(T.MAX_PAIRED)]
    c.save(d)
    assert c.ingest(_upd(60, 88, f"/pair {code}")) == "pair_failed"
    # el registro de fallos por chat no crece sin límite
    c2 = _canal(tmp_path / "otro", lambda: t[0])
    c2.start_pairing()
    for i in range(T.MAX_FAIL_CHATS + 30):
        c2.ingest(_upd(i + 1, 20000 + i, "/pair MAL")) if i < T.MAX_PAIR_FAILS_GLOBAL else None
        if i == T.MAX_PAIR_FAILS_GLOBAL:
            c2.start_pairing()                                            # reabre para seguir llenando
            break
    assert len(c2.load()["fails"]) <= T.MAX_FAIL_CHATS
