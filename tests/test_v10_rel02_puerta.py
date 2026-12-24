"""REL-02 (Plan Maestro v10): puerta de lanzamiento. Cada condición se prueba con un caso que FALLA y otro que pasa; no hay exenciones silenciosas.
Las órdenes pesadas (bandit, pip-audit, npm audit, suites) se sustituyen por un ejecutor falso: aquí se prueba la lógica de la puerta, no esas herramientas.
NO probado aquí: el job `publish` en un runner real."""
import base64
import hashlib
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "backend"))
import release_gate as g  # noqa: E402


REAL = ROOT / "docs/releases/waivers.json"


@pytest.fixture(autouse=True)
def _sin_exenciones_por_defecto(tmp_path, monkeypatch):
    """Cada prueba arranca SIN exenciones (el archivo real lleva las de la 1.2.0); las que quieren el real lo piden con `waivers=REAL`."""
    vacio = tmp_path / "sin-exenciones.json"
    vacio.write_text('{"waivers": []}')
    monkeypatch.setattr(g, "WAIVERS", vacio)


def _un(cid, ctx=None):
    return g.evaluar(ctx or {}, [cid])[0]


@pytest.fixture
def ejecutor(monkeypatch):
    """Sustituye run(): `respuestas` mapea una palabra de la orden → (rc, salida); lo no mapeado devuelve (0, '')."""
    resp = {}

    def falso(cmd, cwd=g.RAIZ, timeout=900, informe=False):
        for k, v in resp.items():
            if k in " ".join(map(str, cmd)):
                return v
        return 0, ""
    monkeypatch.setattr(g, "run", falso)
    return resp


# ── os ──
def _evid(tmp_path, sha="abc123", quitar=(), resultado="success"):
    d = tmp_path / "ev"
    d.mkdir(exist_ok=True)
    for so in g.SISTEMAS:
        if so not in quitar:
            (d / f"tests-{so}.json").write_text(json.dumps({"os": so, "sha": sha, "result": resultado}))
    return str(d)


def test_os_sin_evidencia_falla():
    assert _un("os")["estado"] == "fail"


def test_os_falta_un_sistema(tmp_path):
    r = _un("os", {"evidence_dir": _evid(tmp_path, quitar=["windows"])})
    assert r["estado"] == "fail" and "windows" in r["motivo"]


def test_os_resultado_malo_y_commit_distinto(tmp_path):
    assert _un("os", {"evidence_dir": _evid(tmp_path, resultado="failure")})["estado"] == "fail"
    assert "otro commit" in _un("os", {"evidence_dir": _evid(tmp_path, sha="viejo"), "sha": "nuevo"})["motivo"]


def test_os_en_verde(tmp_path):
    assert _un("os", {"evidence_dir": _evid(tmp_path), "sha": "abc123"})["estado"] == "ok"


# ── seguridad ──
def test_seguridad_con_hallazgo_medio_falla(ejecutor):
    ejecutor["bandit"] = (1, json.dumps({"results": [{"issue_severity": "MEDIUM", "filename": "a.py", "line_number": 3}]}))
    r = _un("seguridad")
    assert r["estado"] == "fail" and "a.py:3" in r["motivo"]


def test_seguridad_informe_ilegible_no_es_verde(ejecutor):
    ejecutor["bandit"] = (127, "no se pudo ejecutar")
    assert _un("seguridad")["estado"] == "fail"


def test_seguridad_solo_bajos_pasa(ejecutor):
    ejecutor["bandit"] = (0, json.dumps({"results": [{"issue_severity": "LOW", "filename": "a.py", "line_number": 1}]}))
    assert _un("seguridad")["estado"] == "ok"


# ── dependencias ──
def test_dependencias_pip_audit_falla(ejecutor):
    ejecutor["pip_audit"] = (1, "Found 1 known vulnerability")
    assert _un("dependencias")["estado"] == "fail"


def test_dependencias_npm_audit_falla_o_sin_red(ejecutor):
    ejecutor["npm"] = (1, "high severity vulnerabilities")
    assert _un("dependencias")["estado"] == "fail"


def test_dependencias_en_verde(ejecutor):
    assert _un("dependencias")["estado"] == "ok"


# ── visual, presupuestos, suites ──
def test_visual_falla_si_el_diseno_cambia(ejecutor):
    ejecutor["design_freeze"] = (1, "hoja cambiada")
    assert _un("visual")["estado"] == "fail"
    ejecutor.clear()
    ejecutor["test_v10_vis01"] = (1, "1 failed")
    assert _un("visual")["estado"] == "fail"


def test_presupuestos_falla_si_se_pasa(ejecutor):
    ejecutor["vis11"] = (1, "AssertionError: 700000 > 614400")
    r = _un("presupuestos")
    assert r["estado"] == "fail" and "700000" in r["motivo"]


def test_suites_en_rojo_nombra_la_que_falla(ejecutor):
    ejecutor["routing_eval"] = (1, "")
    r = _un("suites")
    assert r["estado"] == "fail" and "router" in r["motivo"]
    ejecutor.clear()
    assert _un("suites")["estado"] == "ok"


# ── regresiones ──
def test_regresion_abierta_cierra(monkeypatch):
    monkeypatch.setattr(g, "regresiones_abiertas", lambda: ["| X | y | z | Regresión abierta |"])
    assert _un("regresiones")["estado"] == "fail"
    monkeypatch.setattr(g, "regresiones_abiertas", lambda: [])
    assert _un("regresiones")["estado"] == "ok"


# ── documentación ──
def test_documentacion_incoherente_falla(monkeypatch):
    import check_docs
    monkeypatch.setattr(check_docs, "comprobar_enlaces", lambda *a, **k: ["README.md: «x.png» no existe"])
    assert _un("documentacion")["estado"] == "fail"


def test_documentacion_etiqueta_distinta_de_version(monkeypatch):
    import check_docs
    monkeypatch.setattr(check_docs, "comprobar_enlaces", lambda *a, **k: [])
    monkeypatch.setattr(check_docs, "coherencia_version", lambda *a, **k: [])
    assert "no coincide con VERSION" in _un("documentacion", {"tag": "v0.0.1"})["motivo"]
    v = (ROOT / "VERSION").read_text().strip()
    assert _un("documentacion", {"tag": "v" + v})["estado"] == "ok"


# ── firmados ──
def _release(tmp_path, win="signed", mac="signed", firmar=True, monkeypatch=None):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from app.core import update_verify as uv
    d = tmp_path / "rf"
    d.mkdir()
    (d / "i.exe").write_bytes(b"x")
    (d / "a.cdx.json").write_text(json.dumps({"bomFormat": "CycloneDX", "components": [{"name": "x"}]}))
    (d / "release-status.json").write_text(json.dumps({"signing": {"windows": win, "macos": mac}}))
    (d / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in sorted(d.iterdir())))
    k = Ed25519PrivateKey.generate()
    kf = tmp_path / "k.json"
    kf.write_text(json.dumps({"keys": [base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()]}))
    monkeypatch.setattr(uv, "KEYS_FILE", kf)
    if firmar:
        (d / "SHA256SUMS.sig").write_text(base64.b64encode(k.sign((d / "SHA256SUMS").read_bytes())).decode())
    return str(d)


def test_firmados_sin_carpeta_falla():
    assert _un("firmados")["estado"] == "fail"


def test_firmados_sin_firma_de_sumas_falla(tmp_path, monkeypatch):
    assert _un("firmados", {"release_dir": _release(tmp_path, firmar=False, monkeypatch=monkeypatch)})["estado"] == "fail"


def test_firmados_instalador_sin_firmar_falla(tmp_path, monkeypatch):
    r = _un("firmados", {"release_dir": _release(tmp_path, mac="unsigned", monkeypatch=monkeypatch)})
    assert r["estado"] == "fail" and "macos" in r["motivo"]


def test_firmados_todo_firmado_pasa(tmp_path, monkeypatch):
    assert _un("firmados", {"release_dir": _release(tmp_path, monkeypatch=monkeypatch)})["estado"] == "ok"


# ── ollama / pendientes / exenciones ──
def test_lo_pendiente_bloquea_salvo_que_se_acepte_y_se_registra():
    r = _un("ollama")
    assert r["estado"] == "pending" and not g.abierta([r])
    r2 = _un("ollama", {"allow_pending": True})
    assert g.abierta([r2], True) and "PENDIENTE aceptado" in r2["motivo"]
    assert "Ollama" in g.notas([r2])


def _exenciones(tmp_path, lista):
    f = tmp_path / "w.json"
    f.write_text(json.dumps({"waivers": lista}))
    return str(f)


VER = (ROOT / "VERSION").read_text().strip()


def _w(**kw):
    """Una exención completa y válida (hoy = 2026-11-20 en las pruebas que fijan «today»)."""
    base = {"id": "W-t-1", "check": "firmados", "version": VER, "reason": "sin certificados aún; aviso en las notas de la release",
            "owner": "mantenedor", "created": "2026-11-18", "expires": "2027-03-31", "removal_condition": "cuando existan los secretos de firma"}
    base.update(kw)
    return {k: v for k, v in base.items() if v is not None}


HOY = {"today": "2026-11-20"}


def test_exencion_completa_exime_y_se_registra(tmp_path):
    ok = _un("firmados", {**HOY, "waivers": _exenciones(tmp_path, [_w(expires_at_version="1.3.0")])})
    assert ok["estado"] == "waived" and "EXENTA" in ok["motivo"] and "Resultado real" in ok["motivo"]
    assert "responsable: mantenedor" in ok["motivo"] and "2027-03-31" in ok["motivo"] and "se retira cuando" in ok["motivo"]
    assert ok["exencion"]["owner"] == "mantenedor" and ok["exencion"]["expires"] == "2027-03-31" and ok["exencion"]["id"] == "W-t-1"
    assert "Artefactos firmados" in g.notas([ok]), "lo exento llega a las notas de la release"


@pytest.mark.parametrize("cambio,texto", [
    ({"version": "0.0.0"}, "versión 0.0.0"),
    ({"reason": "corto"}, "demasiado corto"),
    ({"reason": None}, "faltan campos: reason"),
    ({"owner": None}, "faltan campos: owner"),
    ({"owner": "  "}, "faltan campos: owner"),
    ({"expires": None}, "faltan campos: expires"),
    ({"removal_condition": None}, "faltan campos: removal_condition"),
    ({"id": None, "check": "firmados"}, "faltan campos: id"),
    ({"check": "inventada"}, "desconocido"),
    ({"check": "seguridad"}, "no se puede eximir"),
    ({"check": "regresiones"}, "no se puede eximir"),
    ({"expires": "2026-11-19"}, "CADUCADA"),
    ({"expires": "mañana"}, "no es una fecha"),
    ({"created": "18/11/2026"}, "no es una fecha"),
    ({"created": "2026-12-01"}, "futuro"),
    ({"expires": "2026-11-18"}, "posterior a «created»"),
    ({"expires": "2027-12-31"}, "temporal"),
    ({"expires_at_version": VER}, "ya no vale desde la versión"),
    ({"expires_at_version": "0.9.0"}, "ya no vale desde la versión"),
    ({"expires_at_version": "pronto"}, "no es X.Y.Z"),
])
def test_exencion_invalida_no_exime_y_dice_por_que(tmp_path, capsys, cambio, texto):
    r = _un("firmados", {**HOY, "waivers": _exenciones(tmp_path, [_w(**cambio)])})
    assert r["estado"] == "fail", "una exención inválida no abre la puerta"
    assert texto in capsys.readouterr().out


def test_exencion_caduca_con_el_paso_del_tiempo(tmp_path):
    ruta = _exenciones(tmp_path, [_w()])
    assert _un("firmados", {"today": "2027-03-31", "waivers": ruta})["estado"] == "waived"     # el último día aún vale
    assert _un("firmados", {"today": "2027-04-01", "waivers": ruta})["estado"] == "fail"       # caducada


def test_aviso_cuando_caduca_pronto(tmp_path, capsys):
    _un("firmados", {"today": "2027-03-10", "waivers": _exenciones(tmp_path, [_w()])})
    assert "caduca en 21 día(s)" in capsys.readouterr().out


def test_formato_antiguo_sin_campos_ya_no_exime(tmp_path):
    antiguo = {"id": "firmados", "version": VER, "reason": "sin certificados aún; aviso en las notas"}
    assert _un("firmados", {**HOY, "waivers": _exenciones(tmp_path, [antiguo])})["estado"] == "fail"


def test_id_repetido_y_dos_exenciones_del_mismo_chequeo(tmp_path, capsys):
    ex, av = g.cargar_exenciones(VER, Path(_exenciones(tmp_path, [_w(), _w(check="ollama")])), dt_hoy())
    assert list(ex) == ["firmados"] and any("repetido" in a for a in av)
    ex, av = g.cargar_exenciones(VER, Path(_exenciones(tmp_path, [_w(), _w(id="W-t-2")])), dt_hoy())
    assert list(ex) == ["firmados"] and any("segunda exención" in a for a in av)


def dt_hoy():
    import datetime as dt
    return dt.date(2026, 11, 20)


def test_exencion_json_roto_o_forma_rara_no_exime(tmp_path):
    f = tmp_path / "w.json"
    f.write_text("{no es json")
    assert _un("firmados", {"waivers": str(f)})["estado"] == "fail"
    for contenido in ('{"waivers": {"a": 1}}', '{"waivers": [1, "x", null]}', "[]"):
        f.write_text(contenido)
        assert _un("firmados", {**HOY, "waivers": str(f)})["estado"] == "fail"


def test_una_condicion_ok_con_exencion_sigue_ok_y_avisa_que_sobra(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "regresiones_abiertas", lambda: [])
    r = _un("documentacion", {**HOY, "waivers": _exenciones(tmp_path, [_w(check="documentacion")])})
    assert r["estado"] == "ok" and "ya no hace falta" in r["motivo"]


def test_ollama_pendiente_se_exime_sin_allow_pending(tmp_path):
    r = _un("ollama", {**HOY, "waivers": _exenciones(tmp_path, [_w(check="ollama", id="W-t-o")])})
    assert r["estado"] == "waived" and "necesita Ollama" in r["motivo"] and g.abierta([r])


def test_la_release_puede_pasar_con_las_exenciones_del_repo(tmp_path, monkeypatch):
    """Con el archivo REAL de exenciones, `firmados` (fallo) y `ollama` (pendiente) quedan exentas y la puerta se abre si el resto pasa.
    Se fija «today» en la fecha de alta para no depender del reloj: la caducidad real la aplica la puerta el día de la release."""
    monkeypatch.setattr(g, "regresiones_abiertas", lambda: [])
    res = g.evaluar({"today": "2026-11-18", "waivers": str(REAL)}, ["regresiones", "ollama", "firmados"])
    estados = {r["id"]: r["estado"] for r in res}
    assert estados == {"regresiones": "ok", "ollama": "waived", "firmados": "waived"}, res
    assert g.abierta(res)
    n = g.notas(res)
    assert "Artefactos firmados" in n and "mantenedor" in n and "Calidad y tool calling" in n
    informe = tmp_path / "r.json"
    monkeypatch.setattr(g, "evaluar", lambda ctx, ids=None: res)
    assert g.main(["--report", str(informe), "--notes-out", str(tmp_path / "n.md")]) == 0
    d = json.loads(informe.read_text())
    assert d["puerta"] == "abierta" and all(c["exencion"]["owner"] == "mantenedor" for c in d["condiciones"] if c["estado"] == "waived")


def test_las_exenciones_del_repo_caducan_y_la_puerta_lo_respeta():
    """Pasada la caducidad (o en la 1.3.0) las del repositorio dejan de valer."""
    ex, av = g.cargar_exenciones(VER, hoy=__import__("datetime").date(2027, 4, 1))
    assert ex == {} and any("CADUCADA" in a for a in av)


def test_verify_waivers_valida_el_archivo_del_repo_y_rechaza_uno_malo(tmp_path, capsys):
    assert g.main(["--verify-waivers", "--waivers", str(REAL)]) in (0, 1)    # 1 solo si el reloj real ya pasó la caducidad
    mala = tmp_path / "w.json"
    mala.write_text(json.dumps({"waivers": [_w(owner=None)]}))
    assert g.main(["--verify-waivers", "--waivers", str(mala)]) == 1
    buena = tmp_path / "b.json"
    import datetime as dt
    hoy = dt.datetime.now(dt.timezone.utc).date()
    buena.write_text(json.dumps({"waivers": [_w(created=hoy.isoformat(), expires=(hoy + dt.timedelta(days=90)).isoformat())]}))
    assert g.main(["--verify-waivers", "--waivers", str(buena)]) == 0
    vieja = tmp_path / "v.json"
    vieja.write_text(json.dumps({"waivers": [_w(created="2020-01-01", expires="2020-03-01")]}))
    assert g.main(["--verify-waivers", "--waivers", str(vieja)]) == 1, "caducada de verdad con el reloj real"


def test_entorno_no_abre_la_puerta(monkeypatch):
    for k in ("ALLOW_PENDING", "ANDROMEDA_ALLOW_PENDING", "FORCE", "CI", "RELEASE_GATE_SKIP"):
        monkeypatch.setenv(k, "1")
    assert not g.abierta([_un("ollama")])


def test_el_archivo_de_exenciones_del_repo_es_valido_para_esta_version():
    ruta = ROOT / "docs/releases/waivers.json"
    assert ruta.exists(), "debe existir para que el flujo sea explícito"
    datos = json.loads(ruta.read_text())["waivers"]
    import datetime as dt
    for w in datos:
        # valida con la fecha de alta como «hoy»: no depende del reloj (la caducidad real la aplica la puerta el día de la release)
        norm, err, _ = g.validar_exencion(w, w["version"], dt.date.fromisoformat(w["created"]))
        assert norm is not None and not err, (w["id"], err)
        assert w["owner"] == "mantenedor" and w["check"] in g.CONDICIONES and w["check"] not in g.NO_EXIMIBLES
    if VER == "1.2.0":
        assert {w["check"] for w in datos} == {"firmados", "ollama"}, "la 1.2.0 documenta exactamente las dos exenciones de la primera release"
        assert all(w["version"] == "1.2.0" and w.get("expires_at_version") == "1.3.0" for w in datos)


def test_la_checklist_manual_existe_y_dice_que_clicar():
    t = (ROOT / "docs/releases/CHECKLIST-primera-release.md").read_text(encoding="utf-8")
    for frase in ("Private vulnerability reporting", "Settings", "Secrets and variables", "ANDROMEDA_UPDATE_SIGNING_KEY", "WIN_CERT_PFX_BASE64",
                  "MACOS_CERT_P12_BASE64", "APPLE_APP_PASSWORD", "--verify-waivers", "update_keys.json"):
        assert frase in t, frase
    wf = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    for secreto in ("ANDROMEDA_UPDATE_SIGNING_KEY", "WIN_CERT_PFX_BASE64", "WIN_CERT_PASSWORD", "MACOS_CERT_P12_BASE64", "MACOS_CERT_PASSWORD",
                    "MACOS_SIGN_IDENTITY", "APPLE_ID", "APPLE_TEAM_ID", "APPLE_APP_PASSWORD"):
        assert f"secrets.{secreto}" in wf and secreto in t, secreto     # la checklist nombra exactamente los secretos que lee el workflow
    assert (ROOT / "docs/releases/README-waivers.md").is_file()


# ── ejecución completa ──
def test_main_escribe_informe_y_devuelve_1_si_hay_fallos(tmp_path, ejecutor, monkeypatch, capsys):
    monkeypatch.setattr(g, "regresiones_abiertas", lambda: [])
    informe = tmp_path / "r.json"
    rc = g.main(["--only", "regresiones,ollama,os", "--report", str(informe), "--notes-out", str(tmp_path / "n.md")])
    assert rc == 1
    d = json.loads(informe.read_text())
    assert d["puerta"] == "cerrada" and [c["id"] for c in d["condiciones"]] == ["regresiones", "ollama", "os"]
    assert {c["id"]: c["estado"] for c in d["condiciones"]} == {"regresiones": "ok", "ollama": "pending", "os": "fail"}
    assert "PUERTA: CERRADA" in capsys.readouterr().out


def test_main_abierta_si_todo_pasa(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "regresiones_abiertas", lambda: [])
    assert g.main(["--only", "regresiones", "--report", str(tmp_path / "r.json")]) == 0


def test_condicion_desconocida_es_error():
    with pytest.raises(SystemExit):
        g.main(["--only", "nada"])


def test_la_puerta_cubre_las_condiciones_del_plan():
    assert set(g.IDS) == set(g.CONDICIONES) >= {"os", "seguridad", "visual", "presupuestos", "dependencias", "documentacion", "firmados"}


def test_el_workflow_de_release_usa_la_puerta_sin_anularla():
    wf = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
    pasos = wf["jobs"]["publish"]["steps"]
    i = next(i for i, s in enumerate(pasos) if "release_gate.py" in s.get("run", ""))
    s = pasos[i]
    assert not s.get("continue-on-error") and "allow-pending" not in s["run"] and "|| true" not in s["run"] and "if" not in s
    assert i < next(i for i, s in enumerate(pasos) if "action-gh-release" in s.get("uses", ""))
    assert {m["so"] for m in wf["jobs"]["test"]["strategy"]["matrix"]["include"]} == {"linux", "macos", "windows"}
    assert "evidence-" in json.dumps(wf["jobs"]["test"]["steps"]), "cada sistema sube su evidencia"


def test_rechaza_evidencia_copiada_o_incompleta(tmp_path):
    d = Path(_evid(tmp_path))
    for wrong in [[], None, {"os": "macos", "sha": "abc123", "result": "success"},
                  {"os": "windows", "result": "success"},
                  {"os": "windows", "sha": "otro", "result": "success"}]:
        (d / "tests-windows.json").write_text(json.dumps(wrong))
        result = _un("os", {"evidence_dir": d})
        assert result["estado"] == "fail" and "windows" in result["motivo"]


def test_las_vulnerabilidades_ignoradas_no_alcanzan_a_la_app():
    """Se ignora por identificador, igual en la puerta y en el CI, y solo mientras el código afectado no se use."""
    import re
    from pathlib import Path

    from scripts import release_gate as rg
    raiz = Path(__file__).resolve().parents[1]
    ci = (raiz / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert set(re.findall(r"--ignore-vuln (\S+)", ci)) == set(rg.VULNS_NO_ALCANZABLES) == {"GHSA-rr9w-vmjp-9cg9"}
    fuentes = [raiz / "desktop.py", *(raiz / "backend").rglob("*.py"), *(raiz / "cli").rglob("*.py")]
    assert not [f for f in fuentes if "ImageMath" in f.read_text(encoding="utf-8", errors="replace")]


def test_un_informe_largo_se_lee_entero():
    """El informe de bandit pasa de 4.000 caracteres: recortado no era JSON y la puerta no se abría nunca."""
    rc, out = g.run([sys.executable, "-c", "import json, sys; print(json.dumps({'results': ['x' * 9000]})); print('aviso {', file=sys.stderr)"], informe=True)
    assert rc == 0 and len(json.loads(out)["results"][0]) == 9000
