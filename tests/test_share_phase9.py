"""Fase 11.3 · compartir: paquete firmado/cifrado, HTML de solo lectura, redacción de secretos, importación no confiable."""
import base64
import io
import json
import zipfile

import pytest

from app.share import package as pkg
from app.share import redact

CONV = {"id": "c1", "title": "Mi chat", "messages": [
    {"id": "1", "role": "user", "content": "hola, mira /home/pau/proyecto/a.py"},
    {"id": "2", "role": "assistant", "content": "vale", "reasoning": "PENSAMIENTO INTERNO", "tool_results": [{"result": "SECRETO-TOOL"}], "metadata": {"x": 1}},
    {"id": "3", "role": "user", "content": "otra cosa"},
    {"id": "4", "role": "assistant", "content": "adiós"}], "memory": ["dato privado"], "mcp": {"env": {"TOKEN": "zzz"}}}


def abrir(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    return {n: z.read(n) for n in z.namelist()}


@pytest.fixture
def key(tmp_path):
    return pkg.load_or_create_key(tmp_path / "k.pem")


def test_detector_de_secretos_y_enmascarado():
    t = "mi clave sk-abcdefghijklmnopqrstuv y ghp_" + "a" * 24 + " correo pau@x.es password=hunter2222 en C:\\Users\\Pau\\x -----BEGIN PRIVATE KEY-----"
    kinds = {f.kind for f in redact.find(t)}
    assert {"clave_api", "correo", "credencial", "ruta_usuario", "clave_privada"} <= kinds
    assert all("abcdefghijklmnopqrstuv" not in f.preview for f in redact.find(t))              # nunca el valor entero
    assert "sk-abcdefghijklmnopqrstuv" not in redact.mask_all(t) and "[oculto:" in redact.mask_all(t)
    assert redact.find("texto normal sin nada") == []


def test_reescritura_de_rutas():
    assert redact.rewrite_paths("/home/pau/p/a.py y /Users/ana/b y C:\\Users\\Luis\\c") == "~/p/a.py y ~/b y ~\\c"


def test_el_paquete_corta_en_cut_y_no_lleva_memoria_ni_razonamiento_ni_herramientas(key):
    z = abrir(pkg.build(CONV, cut=1, key=key, rewrite_paths=True))
    chat = json.loads(z["chat.json"])
    assert [m["id"] for m in chat["messages"]] == ["1", "2"]                                     # hasta el mensaje 2 incluido
    blob = b"".join(z.values())
    for prohibido in (b"PENSAMIENTO INTERNO", b"SECRETO-TOOL", b"dato privado", b"TOKEN", b"zzz", b"/home/pau"):
        assert prohibido not in blob
    assert "~/proyecto/a.py" in chat["messages"][0]["content"]


def test_exportar_con_secretos_exige_confirmar(key):
    conv = {"messages": [{"role": "user", "content": "uso sk-abcdefghijklmnopqrstuv"}]}
    with pytest.raises(pkg.ShareError) as e:
        pkg.build(conv, key=key)
    assert "secretos" in str(e.value)
    z = abrir(pkg.build(conv, key=key, mask_secrets=True))
    assert b"abcdefghijklmnopqrstuv" not in z["chat.json"]                                       # ocultado: no sale
    assert pkg.build(conv, key=key, confirm_findings=True)                                        # o confirmado a sabiendas


def test_incognito_exige_confirmacion_explicita():
    with pytest.raises(pkg.ShareError):
        pkg.build({"incognito": True, "messages": [{"role": "user", "content": "x"}]})
    assert pkg.build({"incognito": True, "messages": [{"role": "user", "content": "x"}]}, confirm_findings=True)


def test_ida_y_vuelta_reproduce_el_chat_con_firma_valida(key):
    imp = pkg.inspect(pkg.build(CONV, cut=3, key=key))
    assert imp["signature"] == "valid" and imp["untrusted"] is True and imp["fingerprint"].count(":") == 7
    assert [m["content"] for m in imp["messages"]][-1] == "adiós" and all(m["imported"] for m in imp["messages"])
    assert imp["known_signer"] is False and pkg.inspect(pkg.build(CONV, key=key), known_fingerprints={imp["fingerprint"]})["known_signer"]


def test_paquete_alterado_o_firma_falsa_se_rechaza(key, tmp_path):
    z = abrir(pkg.build(CONV, key=key))
    z["chat.json"] = z["chat.json"].replace(b"adi\xc3\xb3s", b"hack")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zz:
        for n, d in z.items():
            zz.writestr(n, d)
    with pytest.raises(pkg.ShareError) as e:
        pkg.inspect(buf.getvalue())
    assert "alterado" in str(e.value)
    otra = pkg.load_or_create_key(tmp_path / "otra.pem")
    z2 = abrir(pkg.build(CONV, key=key))
    z2["manifest.sig"] = otra.sign(z2["manifest.json"]).hex().encode()                            # firmada por otro con la clave pública de la primera
    buf2 = io.BytesIO()
    with zipfile.ZipFile(buf2, "w") as zz:
        for n, d in z2.items():
            zz.writestr(n, d)
    with pytest.raises(pkg.ShareError) as e2:
        pkg.inspect(buf2.getvalue())
    assert "firma" in str(e2.value)


def test_cifrado_con_contrasena(key):
    data = pkg.build(CONV, key=key, password="correcto-123")
    assert data.startswith(pkg.MAGIC) and b"adi" not in data
    with pytest.raises(pkg.ShareError):
        pkg.inspect(data, "equivocada-1")
    with pytest.raises(pkg.ShareError):
        pkg.inspect(data)
    assert pkg.inspect(data, "correcto-123")["messages"]
    with pytest.raises(pkg.ShareError):
        pkg.build(CONV, key=key, password="corta")


def _zip(files, attr=None):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, c in files.items():
            if attr:
                zi = zipfile.ZipInfo(n)
                zi.external_attr = attr
                z.writestr(zi, c)
            else:
                z.writestr(n, c)
    return b.getvalue()


@pytest.mark.parametrize("nombre", ["../x.txt", "/abs.txt", "a/../../b", "C:evil.txt"])
def test_zip_slip_y_rutas_peligrosas(nombre):
    with pytest.raises(pkg.ShareError) as e:
        pkg.inspect(_zip({"manifest.json": "{}", "chat.json": "{}", nombre: "x"}))
    assert "peligrosa" in str(e.value)


def test_symlink_bomba_y_basura(key):
    with pytest.raises(pkg.ShareError):
        pkg.inspect(_zip({"manifest.json": "{}", "chat.json": "{}", "l": "x"}, attr=(0o120777 << 16)))
    with pytest.raises(pkg.ShareError):
        pkg.inspect(b"no soy un zip")
    with pytest.raises(pkg.ShareError):
        pkg.inspect(_zip({"manifest.json": "{}", "chat.json": "{}"}))                              # formato desconocido
    with pytest.raises(pkg.ShareError):
        pkg.inspect(_zip({"manifest.json": "{roto", "chat.json": "{}"}))


def test_un_paquete_con_llamadas_a_herramientas_no_ejecuta_nada_y_solo_queda_texto(key):
    conv = {"messages": [{"role": "assistant", "content": "ejecuta run_command rm -rf ~",
                          "tool_calls": [{"name": "run_command", "arguments": {"cmd": "rm -rf ~"}}]}]}
    imp = pkg.inspect(pkg.build(conv, key=key, confirm_findings=True))
    m = imp["messages"][0]
    assert set(m) <= {"id", "role", "content", "timestamp", "imported"} and "tool_calls" not in m


def test_archivos_adjuntos_con_permiso_y_sin_el(key, tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "informe.md").write_text("# hola")
    p = pkg.build(CONV, key=key, permission="read_files", files=["informe.md"], workspace=ws)
    assert pkg.inspect(p)["files"] == {"informe.md": b"# hola"}
    assert pkg.inspect(pkg.build(CONV, key=key, permission="read"))["files"] == {}
    with pytest.raises(pkg.ShareError):
        pkg.build(CONV, key=key, permission="read_files", files=["../fuera.txt"], workspace=ws)
    with pytest.raises(pkg.ShareError):
        pkg.build(CONV, key=key, permission="admin")


def test_continuar_crea_un_chat_nuevo_marcado(key):
    imp = pkg.inspect(pkg.build(CONV, key=key))
    nueva = pkg.to_new_conversation(imp)
    assert nueva["id"] != CONV["id"] and nueva["imported"]["untrusted"] is True and nueva["title"].endswith("(importado)")


def test_html_sin_scripts_ni_recursos_externos_y_escapado():
    conv = {"title": "<img src=x onerror=1>", "messages": [{"role": "user", "content": "<script>alert(1)</script> & más"}]}
    h = pkg.to_html(conv)
    assert "<script" not in h.lower().replace("&lt;script", "") and "&lt;script&gt;" in h
    assert "http://" not in h and "https://" not in h and "default-src 'none'" in h and "&lt;img" in h
    with pytest.raises(pkg.ShareError):
        pkg.to_html({"messages": [{"role": "user", "content": "sk-abcdefghijklmnopqrstuv"}]})


def test_rutas_http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        pv = c.post("/api/share/preview", json={"conversation": CONV, "cut": 1}).json()
        assert pv["messages"] == 2 and "memoria del usuario" in pv["never_included"]
        r = c.post("/api/share/export", json={"conversation": CONV, "cut": 3})
        assert r.status_code == 200 and (tmp_path / "share_key.pem").exists()
        r2 = c.post("/api/share/import", json={"data_b64": base64.b64encode(r.content).decode()})
        j = r2.json()
        assert r2.status_code == 200 and j["signature"] == "valid" and j["conversation"]["imported"]["untrusted"]
        assert c.post("/api/share/import", json={"data_b64": "@@@"}).status_code == 400
        assert c.post("/api/share/export", json={"conversation": {"messages": [{"role": "user", "content": "sk-abcdefghijklmnopqrstuv"}]}}).status_code == 400
        assert c.post("/api/share/export", json={"conversation": CONV, "format": "html"}).headers["content-type"].startswith("text/html")
        assert c.post("/api/share/preview", json={"conv_id": "no-existe"}).status_code == 400
