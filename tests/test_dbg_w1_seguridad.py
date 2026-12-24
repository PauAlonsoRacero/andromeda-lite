"""DBG W1 (maestro ver4.2 §7.1): seguridad. Cada prueba falla sin su cambio."""
import asyncio
import os
from pathlib import Path

import httpx
import pytest

from app.agent import sandbox
from app.core import permissions as perm
from app.core import sensitive_paths as sp
from app.core.workspace import Workspace, WorkspaceError, _resolve_inside


# ── DBG-025 ─────────────────────────────────────────────────────────────────────────────────────────────────────
NUEVAS = (".vault-token", ".config/doctl", ".cargo/credentials.toml", ".m2/settings.xml", ".gradle/gradle.properties", ".yarnrc.yml",
          ".config/pip", ".nuget/NuGet", ".python_history", ".psql_history", ".mysql_history", ".sqlite_history", ".node_repl_history",
          ".local/share/fish/fish_history", "Library/Application Support/BraveSoftware", "Library/Application Support/Microsoft Edge",
          "Library/Application Support/Arc", "Library/Application Support/Vivaldi", "Library/Application Support/com.operasoftware.Opera",
          "Library/Application Support/Signal", "Library/Application Support/1Password", ".config/BraveSoftware", ".config/microsoft-edge",
          ".config/Signal", ".config/1Password", "AppData/Local/BraveSoftware", "AppData/Roaming/Signal", "AppData/Roaming/1Password")


@pytest.mark.parametrize("ruta", NUEVAS)
def test_dbg025_ruta_sensible_y_en_seatbelt(ruta, tmp_path):
    home = tmp_path / "home"
    assert sp.is_sensitive(home / ruta / "x", home=home) or sp.is_sensitive(home / ruta, home=home)
    perfil = sandbox.seatbelt_profile(tmp_path / "proy", home="/Users/pau")
    assert f'(subpath "/Users/pau/{ruta}")' in perfil


# ── DBG-027 ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_dbg027_seatbelt_niega_exec_de_osascript_open_launchctl(tmp_path):
    perfil = sandbox.seatbelt_profile(tmp_path, home="/Users/pau")
    linea = next(ln for ln in perfil.splitlines() if ln.startswith("(deny process-exec"))
    for b in ("/usr/bin/osascript", "/usr/bin/open", "/bin/launchctl"):
        assert f'(literal "{b}")' in linea


# ── DBG-056 ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_dbg056_bwrap_sin_capacidades_y_entorno_limpio(tmp_path):
    a = sandbox._bwrap_args(tmp_path, network=False)
    assert a[a.index("--cap-drop") + 1] == "ALL"
    assert "--clearenv" in a and a.index("--clearenv") < min(i for i, x in enumerate(a) if x == "--setenv")
    i = a.index("PATH")
    assert a[i - 1] == "--setenv" and a[i + 1].startswith("/usr")
    assert a[-1] == "--" and "--die-with-parent" in a


# ── DBG-030 ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("ruta", ["a\x00b", "carpeta/\x00", "\x00"])
def test_dbg030_byte_nulo_es_workspace_error(tmp_path, ruta):
    with pytest.raises(WorkspaceError):
        _resolve_inside(tmp_path, ruta)


def test_dbg030_ruta_http_da_400(tmp_path, monkeypatch):
    from fastapi import FastAPI

    from app.routes import files as rf
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    a = FastAPI()
    a.include_router(rf.router, prefix="/api/files")

    async def main():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a), base_url="http://t") as c:
            return await c.get("/api/files/read", params={"path": "a\x00b"})
    assert asyncio.run(main()).status_code == 400


# ── DBG-031 ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nombre,esperado", [(".env", True), (".env.production", True), ("clave.pem", True), ("id_rsa", True),
                                              ("id_ed25519", True), ("credentials.json", True), ("cert.p12", True),
                                              (".env.example", False), ("id_rsa.pub", False), ("notas.txt", False), ("env.py", False)])
def test_dbg031_nombres_secretos(nombre, esperado):
    assert sp.is_secret_name("proyecto/" + nombre) is esperado


def test_dbg031_leer_secreto_del_proyecto_marca_reads_private(tmp_path):
    w = Workspace(root=tmp_path, versions=False)
    (tmp_path / ".env").write_text("TOKEN=ficticio", encoding="utf-8")
    (tmp_path / "notas.txt").write_text("hola", encoding="utf-8")
    ses = perm.session_for("c-dbg031", new=True)
    assert w.read("notas.txt") == "hola" and not ses.reads_private
    assert w.read(".env") == "TOKEN=ficticio" and ses.reads_private          # la lectura legítima no se bloquea, pero queda marcada
    ses2 = perm.session_for("c-dbg031b", new=True)
    w.read_range(".env")
    assert ses2.reads_private


def test_dbg031_con_contenido_externo_y_salida_la_trifecta_pide_confirmar(tmp_path):
    w = Workspace(root=tmp_path, versions=False)
    (tmp_path / "id_rsa").write_text("-----ficticio-----", encoding="utf-8")
    ses = perm.session_for("c-dbg031c", new=True)
    w.read("id_rsa")
    ses.sees_untrusted = ses.can_exfiltrate = True
    assert ses.trifecta


# ── DBG-043 (absorbida por N42-001): el digest separa conversaciones ────────────────────────────────────────────
def test_dbg043_digest_distinto_por_conversacion():
    a = perm.ToolCall("model", "write_file", {"path": "a"}, context={"conv": "c1"})
    b = perm.ToolCall("model", "write_file", {"path": "a"}, context={"conv": "c2"})
    assert a.digest() != b.digest()


# ── DBG-028 (absorbida): copiar carpeta con enlace simbólico externo no saca datos de fuera ────────────────────
@pytest.mark.skipif(os.name == "nt", reason="symlink")
def test_dbg028_copy_rechaza_symlink_externo(tmp_path):
    fuera = tmp_path / "fuera"; fuera.mkdir(); (fuera / "secreto.txt").write_text("s", encoding="utf-8")
    ws = tmp_path / "ws"; (ws / "d").mkdir(parents=True)
    (ws / "d" / "enlace").symlink_to(fuera)
    w = Workspace(root=ws, versions=False)
    with pytest.raises(WorkspaceError):
        w.copy("d", "d2")
    assert not (ws / "d2").exists()


# ── DBG-024 ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nombre", ["x.bat", "x.CMD", "x.com", "x.scr", "x.msi", "x.ps1", "x.vbs", "x.lnk", "x.url", "x.command",
                                    "x.pkg", "x.dmg", "x.sh", "x.jar", "x.AppImage", "x.desktop", "Foo.app"])
def test_dbg024_open_in_default_bloquea_ejecutables(tmp_path, monkeypatch, nombre):
    from fastapi import FastAPI

    from app.routes import files as rf
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    (tmp_path / nombre).write_text("x", encoding="utf-8")
    llamadas = []
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: llamadas.append(a))
    a = FastAPI()
    a.include_router(rf.router, prefix="/api/files")

    async def main(app_id):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a), base_url="http://t") as c:
            return await c.post("/api/files/open-in", json={"path": nombre, "app": app_id})
    r = asyncio.run(main("default"))
    assert r.status_code == 409 and r.json() == {"error_key": "files.open_failed", "reason": "files.open_blocked"} and not llamadas
    llamadas.clear()
    asyncio.run(main("reveal"))                                              # «mostrar en carpeta» sigue permitido (no devuelve 409)


def test_dbg024_archivo_normal_no_se_bloquea(tmp_path):
    from app.routes.files import open_blocked
    f = tmp_path / "nota.md"; f.write_text("x", encoding="utf-8")
    assert not open_blocked(f)


# ── DBG-045 ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_dbg045_prueba_las_demas_ips_si_la_primera_no_conecta():
    from app.core import safe_fetch as sf

    async def resolver(host):
        return ["93.184.216.34", "93.184.216.35"]
    vistos = []

    def handler(request):
        vistos.append(request.url.host)
        if request.url.host.endswith(".34"):
            raise httpx.ConnectError("no conecta")
        return httpx.Response(200, headers={"content-type": "text/plain"}, text="hola")
    r = asyncio.run(sf.fetch("https://ejemplo.test/x", resolve=resolver,
                             client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))))
    assert r["status"] == 200 and r["body"] == b"hola" and len(vistos) == 2


def test_dbg045_si_ninguna_ip_conecta_falla_cerrado():
    from app.core import safe_fetch as sf

    async def resolver(host):
        return ["93.184.216.34"]

    def handler(request):
        raise httpx.ConnectError("no")
    with pytest.raises(sf.FetchBlocked):
        asyncio.run(sf.fetch("https://ejemplo.test/x", resolve=resolver,
                             client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))))


# ── DBG-044 (parte verify en streaming) ─────────────────────────────────────────────────────────────────────────
def test_dbg044_verify_en_streaming_detecta_manipulacion(tmp_path):
    from app.core.audit import AuditLog
    log = AuditLog(tmp_path)
    for i in range(5):
        log.record("s", f"t{i}", {"i": i}, 1.0, True, 10)
    assert log.verify() == (True, 5)
    lineas = log.path.read_text(encoding="utf-8").splitlines()
    lineas[2] = lineas[2].replace('"ok": true', '"ok": false')
    log.path.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    ok, n = log.verify()
    assert ok is False and n == 2
