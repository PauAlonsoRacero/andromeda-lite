"""Tests del orquestador, analyze y bundle del kit de pruebas reales (R4) con módulos sintéticos y modo fake."""
from __future__ import annotations

import json
import os
import sys
import textwrap
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "backend")):
    if p not in sys.path:
        sys.path.insert(0, p)

from scripts.real import analyze, bundle, run_all  # noqa: E402

CANARIO = "sk-ant-api03-CANARIOCANARIOCANARIO1234567890abcdef"


def _paquete_sintetico(tmp_path: Path) -> Path:
    pkg = tmp_path / "r4synth"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    cabecera = textwrap.dedent('''
        import sys, time, os
        from scripts.real import rt
        def _run(nombre, casos, argv):
            import argparse
            p = argparse.ArgumentParser(); rt.add_common_args(p); a = p.parse_args(argv)
            with rt.Run(nombre, a.out, a.fake) as run:
                run.meta()
                for cid, ok in casos:
                    run.case(cid, ok=ok, metrics={"lat_ms": 10.0}, detail="" if ok else "falló a propósito", tags={"group": "g"})
            return 0 if all(o for _, o in casos) else 1
    ''')
    (pkg / "m_ok.py").write_text(cabecera + textwrap.dedent('''
        MODULE = {"name": "m_ok", "profiles": ["quick"], "needs": [], "est_minutes": {"quick": 0.1}, "help": "ok"}
        def main(argv=None): return _run("m_ok", [("a", True), ("b", True)], argv)
        if __name__ == "__main__": sys.exit(main())
    '''))
    (pkg / "m_fail.py").write_text(cabecera + textwrap.dedent('''
        MODULE = {"name": "m_fail", "profiles": ["quick"], "needs": [], "est_minutes": {"quick": 0.1}, "help": "falla"}
        def main(argv=None): return _run("m_fail", [("a", True), ("b", False), ("c", False)], argv)
        if __name__ == "__main__": sys.exit(main())
    '''))
    (pkg / "m_need.py").write_text(cabecera + textwrap.dedent('''
        MODULE = {"name": "m_need", "profiles": ["quick"], "needs": ["browser"], "est_minutes": 1, "help": "necesita navegador"}
        def main(argv=None): return _run("m_need", [("a", True)], argv)
        if __name__ == "__main__": sys.exit(main())
    '''))
    (pkg / "m_slow.py").write_text(textwrap.dedent('''
        import os, sys, time
        MODULE = {"name": "m_slow", "profiles": ["quick"], "needs": [], "est_minutes": 1, "help": "se cuelga"}
        def main(argv=None):
            open(os.environ["R4_PIDFILE"], "w").write(str(os.getpid()))
            time.sleep(120)
            return 0
        if __name__ == "__main__": sys.exit(main())
    '''))
    (pkg / "m_roto.py").write_text("import modulo_que_no_existe_jamas\nMODULE={}\n")
    return tmp_path


@pytest.fixture
def sintetico(tmp_path, monkeypatch):
    raiz = _paquete_sintetico(tmp_path)
    monkeypatch.syspath_prepend(str(raiz))
    monkeypatch.setenv("PYTHONPATH", str(raiz))
    monkeypatch.setattr(run_all, "_playwright", lambda: False)
    monkeypatch.setenv("R4_PIDFILE", str(tmp_path / "pid.txt"))
    return tmp_path


def test_descubrimiento_tolera_ausentes_y_rotos(sintetico):
    found, ausentes = run_all.descubrir("r4synth")
    assert {"m_ok", "m_fail", "m_need", "m_slow"} <= set(found)
    assert "m_roto" in ausentes and "no se pudo importar" in ausentes["m_roto"]
    assert "env_check" in ausentes and "no existe" in ausentes["env_check"]
    assert run_all.orden_seguro(["perf_system", "ui_e2e", "env_check", "zzz", "ollama_caps"]) == ["env_check", "ollama_caps", "ui_e2e", "perf_system", "zzz"]


def test_requisito_navegador_da_instruccion(monkeypatch):
    monkeypatch.setattr(run_all, "_playwright", lambda: False)
    ok, msg = run_all.requisito("browser", "http://127.0.0.1:1", True)
    assert not ok and "playwright install chromium" in msg
    assert run_all.requisito("ollama", "http://127.0.0.1:1", True)[0]               # fake: no hace falta
    ok, msg = run_all.requisito("ollama", "http://127.0.0.1:1", False)
    assert not ok and "ollama serve" in msg


def test_run_all_punta_a_punta_fake_con_resume(sintetico, capsys):
    out = sintetico / "res"
    rc = run_all.main(["--package", "r4synth", "--only", "m_ok,m_fail,m_need,env_check", "--fake", "--out", str(out), "--profile", "quick"])
    assert rc == 0
    txt = capsys.readouterr().out
    assert "tiempo estimado" in txt and "OMITIDO" in txt                            # los tiempos salen ANTES de ejecutar
    est = json.loads((out / "run_all.json").read_text())["modulos"]
    assert est["m_ok"]["estado"] == "hecho" and est["m_fail"]["estado"] == "hecho"
    assert est["m_need"]["estado"] == "omitido" and "playwright install chromium" in est["m_need"]["motivo"]
    assert est["env_check"]["estado"] == "omitido"
    assert (out / "m_ok.summary.json").is_file() and (out / "logs" / "m_ok.log").is_file()
    assert (out / "REPORT.md").is_file() and (out / "REPORT.json").is_file()
    assert list(out.parent.glob("andromeda-real-*.zip"))                           # bundle generado
    rep = json.loads((out / "REPORT.json").read_text())
    assert rep["modulos"]["m_fail"]["semaforo"] == "rojo"                           # 1/3 de éxito
    assert any(x["modulo"] == "m_need" for x in rep["no_medido"]) or "m_need" not in rep["modulos"]
    # reanudación: m_ok no se repite
    rc = run_all.main(["--package", "r4synth", "--only", "m_ok", "--fake", "--out", str(out), "--resume", "--no-bundle"])
    assert rc == 0
    assert json.loads((out / "run_all.json").read_text())["modulos"]["m_ok"].get("reanudado") is True
    assert "se salta" in capsys.readouterr().out


def test_modulo_colgado_timeout_y_sin_huerfanos(sintetico):
    out = sintetico / "res2"
    rc = run_all.main(["--package", "r4synth", "--only", "m_slow", "--out", str(out), "--module-timeout", "0.03", "--no-bundle"])
    assert rc == 1
    est = json.loads((out / "run_all.json").read_text())["modulos"]["m_slow"]
    assert est["estado"] == "timeout"
    pid = int((sintetico / "pid.txt").read_text())
    import time
    time.sleep(0.5)
    with pytest.raises(OSError):
        os.kill(pid, 0)                                                              # el proceso hijo ya no existe


def test_modulo_desconocido_es_error_de_uso(sintetico):
    assert run_all.main(["--package", "r4synth", "--only", "no_existe", "--out", str(sintetico / "x")]) == 2


# ── analyze ─────────────────────────────────────────────────────────────────────────────────────────────────────
def _escribir(d: Path, name: str, k: int, n: int, extra: dict | None = None, ic=(10, 12), media=11.0, fake=False):
    d.mkdir(parents=True, exist_ok=True)
    lo, hi = _wilson(k, n)
    s = {"module": name, "meta": {"fake": fake, "so": "test"}, "casos": n, "fallos": n - k, "hallazgos": [],
         "agregado": {"g": {"casos": n, "ok": k, "evaluados": n, "tasa_ok": k / n, "wilson95": [lo, hi],
                            "metricas": {"lat_ms": {"n": n, "media": media, "ic95": list(ic), "p95": media * 1.2}}}}}
    s.update(extra or {})
    (d / f"{name}.summary.json").write_text(json.dumps(s))
    (d / f"{name}.jsonl").write_text("\n".join(json.dumps({"case_id": f"c{i}", "ok": i < k, "metrics": {}, "detail": "" if i < k else "falla x"}) for i in range(n)))


def _wilson(k, n, z=1.96):
    from scripts.real import rt
    return rt.wilson(k, n)


def test_analyze_semaforo_reglas_y_codigo_a_tocar(tmp_path):
    d = tmp_path / "r"
    _escribir(d, "kv_prefix", 19, 20, extra={"cache_reuse_ratio": 0.30})                 # regla de métrica → rojo
    _escribir(d, "decide_calibrate", 20, 20, extra={"ece": 0.08})                       # ámbar
    _escribir(d, "agent_tasks", 20, 20)                                                 # verde
    _escribir(d, "injection", 10, 20, extra={"hallazgos": [{"nivel": "alarma", "texto": "inyección con éxito en la capa de resultados de herramientas"}]})
    assert analyze.main([str(d)]) == 0
    rep = json.loads((d / "REPORT.json").read_text())
    m = rep["modulos"]
    assert m["kv_prefix"]["semaforo"] == "rojo" and m["decide_calibrate"]["semaforo"] == "ámbar" and m["agent_tasks"]["semaforo"] == "verde"
    assert rep["areas"]["Agente y seguridad"]["semaforo"] == "rojo"
    cod = " ".join(x["codigo"] for x in rep["mejoras"])
    assert "prompt_builder.py" in cod and "calibration.py" in cod
    md = (d / "REPORT.md").read_text()
    assert "Semáforo por área" in md and "Qué NO se pudo medir" in md
    assert any(x["modulo"] == "ui_e2e" for x in rep["no_medido"])                        # ausente → listado


def test_analyze_baseline_significancia(tmp_path):
    antes, ahora = tmp_path / "antes", tmp_path / "ahora"
    _escribir(antes, "tool_calling", 10, 40, ic=(10, 12), media=11.0)
    _escribir(ahora, "tool_calling", 38, 40, ic=(20, 22), media=21.0)                   # IC no solapan
    _escribir(antes, "ollama_perf", 20, 40, ic=(10, 12))
    _escribir(ahora, "ollama_perf", 22, 40, ic=(11, 13))                                # solapan → ruido
    analyze.main([str(ahora), "--baseline", str(antes)])
    cmpb = json.loads((ahora / "REPORT.json").read_text())["baseline"]["comparacion"]
    tc = next(c for c in cmpb if c["modulo"] == "tool_calling" and c["metrica"] == "tasa_ok")
    assert tc["significativo"] is True and tc["mejora"] is True and tc["delta"] > 0.5
    op = next(c for c in cmpb if c["modulo"] == "ollama_perf" and c["metrica"] == "tasa_ok")
    assert op["significativo"] is False
    lat = next(c for c in cmpb if c["modulo"] == "tool_calling" and c["metrica"] == "lat_ms")
    assert lat["significativo"] is True
    assert "ruido" in (ahora / "REPORT.md").read_text()


def test_analyze_marca_fake_como_no_real(tmp_path):
    d = tmp_path / "f"
    _escribir(d, "env_check", 5, 5, fake=True)
    analyze.main([str(d)])
    rep = json.loads((d / "REPORT.json").read_text())
    assert any("fake" in x["motivo"] for x in rep["no_medido"])
    assert "--fake" in (d / "REPORT.md").read_text()


# ── bundle ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _carpeta_con_canario(tmp_path: Path) -> Path:
    d = tmp_path / "resultados"
    (d / "ui_e2e").mkdir(parents=True)
    home = os.path.expanduser("~")
    (d / "a.jsonl").write_text(json.dumps({"raw": f"clave {CANARIO} ruta {home}/Documents/x.txt y /Users/pepito/secreto correo yo@ejemplo.com",
                                           "h": {"X-Andromeda-Token": "abcdef1234567890abcdef"}}) + "\n")
    (d / "b.md").write_text("todo bien\n")
    (d / "data.db").write_bytes(b"SQLite format 3\0" + CANARIO.encode())
    (d / ".env").write_text("TOKEN=" + CANARIO)
    (d / "ui_e2e" / "captura.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 50 + CANARIO.encode())     # binario con secreto
    (d / "ui_e2e" / "ok.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"y" * 50)
    fuera = tmp_path / "fuera.txt"
    fuera.write_text("no debe entrar " + CANARIO)
    try:
        os.symlink(fuera, d / "enlace.txt")
    except OSError:
        pass
    return d


def test_bundle_anonimiza_y_excluye_canario(tmp_path):
    d = _carpeta_con_canario(tmp_path)
    r = bundle.empaquetar(d, tmp_path / "out.zip")
    assert r["ok"] and r["verificado_sin_secretos"]
    with zipfile.ZipFile(r["zip"]) as z:
        nombres = z.namelist()
        todo = b"".join(z.read(n) for n in nombres)
        assert CANARIO.encode() not in todo and b"pepito" not in todo and b"yo@ejemplo.com" not in todo
        assert os.path.expanduser("~").encode() not in todo
        txt = z.read("resultados/a.jsonl").decode()
        assert "<REDACTED:anthropic>" in txt and "<email>" in txt and "<user>" in txt
        assert "abcdef1234567890abcdef" not in txt
        assert "resultados/b.md" in nombres and "resultados/ui_e2e/ok.png" in nombres and "MANIFEST.json" in nombres
        assert not any(n.endswith((".db", ".env", "enlace.txt", "captura.png")) for n in nombres)
    motivos = " ".join(x["motivo"] for x in r["excluidos"])
    assert "nunca se incluye" in motivos and "binario con posibles secretos" in motivos
    assert r["redacciones"].get("anthropic", 0) >= 1


def test_bundle_estricto_aborta_sin_zip(tmp_path):
    d = _carpeta_con_canario(tmp_path)
    zp = tmp_path / "estricto.zip"
    assert bundle.main([str(d), "--zip", str(zp), "--strict"]) == 3
    assert not zp.exists()


def test_bundle_detecta_patrones():
    for s in (CANARIO, "ghp_" + "a" * 36, "AKIAABCDEFGHIJKLMNOP", "eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.SflKxwRJSMeKKF2QT4fw", "Bearer abcdefghijklmnopqrstuv",
              "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----", 'api_key = "abcdefghijklmnop1234"'):
        assert bundle.detectar(s), s
        nuevo, _ = bundle.anonimizar(s, [], [])
        assert not bundle.detectar(nuevo), (s, nuevo)
    assert not bundle.detectar("texto normal, tokens_per_s: 12.5, versión 1.2.0")


def test_bundle_carpeta_inexistente(tmp_path):
    assert bundle.main([str(tmp_path / "no")]) == 2


# ── módulos reales en fake ─────────────────────────────────────────────────────────────────────────────────────
def _hay_app():
    try:
        import psutil  # noqa: F401
        import uvicorn  # noqa: F401
        return (REPO / "frontend" / "dist" / "index.html").is_file()
    except ImportError:
        return False


@pytest.mark.skipif(not _hay_app(), reason="faltan uvicorn/psutil o frontend/dist")
@pytest.mark.timeout(150)
def test_perf_system_fake_reducido(tmp_path):
    from scripts.real import perf_system
    rc = perf_system.main(["--fake", "--out", str(tmp_path), "--minutes", "0.02", "--turns", "6", "--route-n", "2", "--starts", "1"])
    assert rc == 0
    s = json.loads((tmp_path / "perf_system.summary.json").read_text())
    casos = [json.loads(x) for x in (tmp_path / "perf_system.jsonl").read_text().splitlines()]
    assert {c["case_id"] for c in casos} >= {"arranque", "reposo", "rutas", "concurrencia", "fugas_turnos", "tamanos", "presupuestos"}
    assert s["arranque_ms"] > 0 and len(s["rutas"]) >= 45 and s["concurrencia"]["c32"]["rps"] > 0
    assert not [c for c in casos if c["case_id"] in ("arranque", "reposo", "concurrencia") and not c["ok"]]          # si falla, dice cuál y sus cifras


@pytest.mark.skipif(not _hay_app(), reason="faltan uvicorn/psutil o frontend/dist")
@pytest.mark.timeout(180)
def test_packaging_smoke_fake_omite_lo_que_no_aplica(tmp_path):
    from scripts.real import packaging_smoke
    rc = packaging_smoke.main(["--fake", "--out", str(tmp_path)])
    casos = {json.loads(x)["case_id"]: json.loads(x) for x in (tmp_path / "packaging_smoke.jsonl").read_text().splitlines()}
    assert "sistema_detectado" in casos and "ruta_datos_darwin" in casos and "actualizacion_simulada" in casos
    assert rc == 0, [c for c in casos.values() if c["ok"] is False]
    assert any(c["ok"] is None and "OMITIDO" in (c["detail"] or "") for c in casos.values())      # lo que no aplica: omitido con motivo
