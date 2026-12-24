"""HF 1.2 (SkillForge): estándar L1/L2/L3, linter, solapes, ablate, sello y scripts de las skills core."""
from __future__ import annotations

import csv
import http.server
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.skills import ablate, depth, lint, overlap, secscan, spec, verified  # noqa: E402
from app.skills.loader import SkillRegistry  # noqa: E402

CORE = ("code-review", "debugging", "data-analysis", "crear-docx", "crear-pptx", "crear-xlsx")
SKILLS = ROOT / "config" / "skills"
SCRIPT = {s: next((SKILLS / s / "scripts").glob("*.py")) for s in CORE}


# ── una skill mínima que cumple el estándar ─────────────────────────────────────────────────────────────────────────
BUENA = """---
name: demo-forja
description: 'Prueba de la forja de skills. Úsala cuando haya que probar la forja.'
license: MIT
triggers: [forjar skills, probar la forja]
non_triggers: [forjar metal en frío]
required_tools: [read_file]
permissions: {read: ['**/*.csv'], write: [], network: [], commands: []}
---
1. Lee el archivo.
2. Ejecuta `scripts/ok.py`.

## Recuperación de errores
| Fallo | Diagnóstico | Arreglo |
|---|---|---|
| a | b | c |
| d | e | f |

## Cuándo no usarla
Nunca.

## Formato de salida
Texto.

## Verificación
Mira.
"""
CASOS = {"skill": "demo-forja", "version": 1, "cases": [
    {"id": "a", "prompt": "Quiero probar la forja de skills con un caso", "should_activate": True, "assertions": [{"type": "contains", "value": "bien"}]},
    {"id": "b", "prompt": "Hay que forjar skills nuevas para la forja", "should_activate": True, "assertions": [{"type": "script", "value": "scripts/ok.py"}]},
    {"id": "n", "prompt": "Gracias por todo", "should_activate": False}]}
OK_PY = "import json, sys\ntry:\n    sys.exit(0 if json.load(open(sys.argv[1])).get('ok') else 1)\nexcept ValueError:\n    sys.exit(1)\n"


def _skill(tmp: Path, md: str = BUENA, casos=CASOS, script: str = OK_PY) -> Path:
    d = tmp / "skills" / "demo-forja"
    (d / "scripts").mkdir(parents=True)
    (d / "evals").mkdir()
    (d / "SKILL.md").write_text(md, encoding="utf-8")
    (d / "scripts" / "ok.py").write_text(script, encoding="utf-8")
    if casos is not None:
        (d / "evals" / "cases.json").write_text(json.dumps(casos), encoding="utf-8")
    return d


def _errores(d: Path, **kw) -> set[str]:
    return {f.rule for f in lint.lint_folder(d, **kw) if f.level == "error"}


# ── permisos ────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("malo", [
    {"read": ["**"]}, {"read": ["*"]}, {"read": ["**/*"]}, {"read": ["/etc/passwd"]}, {"read": ["../x"]}, {"read": ["~/x"]}, {"write": ["C:\\x"]},
    {"network": ["*"]}, {"commands": ["bash"]}, {"commands": ["sudo"]}, {"commands": ["rm -rf"]}, {"commands": ["*"]}, {"otra": []}, {"read": "**/*.csv"}, []])
def test_permisos_amplios_o_mal_escritos_se_rechazan(malo):
    assert spec.parse_permissions(malo)[1]


def test_permisos_minimos_y_rutas():
    p, err = spec.parse_permissions({"read": ["**/*.csv", "datos/"], "commands": ["git"], "network": ["api.github.com"]})
    assert not err and p["write"] == [] and p["commands"] == ["git"]
    assert spec.path_allowed(p["read"], "a/b/x.csv") and spec.path_allowed(p["read"], "x.csv") and spec.path_allowed(p["read"], "datos/y/z.bin")
    assert not spec.path_allowed(p["read"], "x.csv.env") and not spec.path_allowed(p["read"], "otros/z.bin")
    assert not spec.path_allowed(["*.csv"], "sub/x.csv")


def test_el_escaner_acepta_permisos_minimos_y_sigue_marcando_los_amplios():
    def reglas(bloque):
        md = f"---\nname: x\ndescription: d\n{bloque}\n---\nHola\n".encode()
        return {f.rule for f in secscan.scan_files({"SKILL.md": md}).findings}
    assert "excess-permissions" not in reglas("permissions:\n  read: ['**/*.csv']")
    assert "excess-permissions" in reglas("permissions:\n  read: ['*']")
    assert "excess-permissions" in reglas("permissions: '*'")
    assert "excess-permissions" in reglas("allowed-tools: '*'")


# ── linter ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_la_skill_minima_pasa(tmp_path):
    assert lint.lint_folder(_skill(tmp_path), strict=True, plantilla=True) == []


@pytest.mark.parametrize("quita,pone,regla", [
    ("non_triggers: [forjar metal en frío]\n", "", "non_triggers"),
    ("[forjar metal en frío]", "[metal]", "non_triggers"),                         # una sola palabra no descarta nada
    ("triggers: [forjar skills, probar la forja]\n", "", "triggers"),
    ("[read_file]", "[leer_mentes]", "required_tools"),
    ("network: []", "network: [api.github.com]", "permissions"),
    ("read: ['**/*.csv']", "read: ['**']", "permissions"),
    ("| d | e | f |\n", "", "recuperacion"),
    ("| a | b | c |", "| a | b |", "recuperacion"),
    ("1. Lee el archivo.\n2. Ejecuta", "Lee el archivo.\nEjecuta", "pasos"),
    ("`scripts/ok.py`", "el script", "scripts"),
    ("license: MIT\n", "license: MIT\nverified: true\n", "verified"),
])
def test_cada_regla_del_estandar(tmp_path, quita, pone, regla):
    assert quita in BUENA
    assert regla in _errores(_skill(tmp_path, BUENA.replace(quita, pone, 1)))


def test_limite_de_lineas_referencias_planas_script_roto_y_secretos(tmp_path):
    d = _skill(tmp_path, BUENA + "\n".join("x" for _ in range(300)))
    assert "cuerpo" in _errores(d)
    d = _skill(tmp_path / "b")
    (d / "references" / "sub").mkdir(parents=True)
    (d / "references" / "sub" / "a.md").write_text("hola", encoding="utf-8")
    assert "referencias" in _errores(d)
    assert "scripts" in _errores(_skill(tmp_path / "c", script="def f(:\n"))
    d = _skill(tmp_path / "d")
    (d / "references").mkdir()
    (d / "references" / "n.md").write_text("clave: ghp_" + "a1B2" * 9 + "\n", encoding="utf-8")
    assert "seguridad" in _errores(d)


@pytest.mark.parametrize("cambio", [
    lambda c: c["cases"].pop(0), lambda c: c["cases"].pop(2), lambda c: c.update(skill="otra"),
    lambda c: c["cases"][0].update(assertions=[]), lambda c: c["cases"][0].update(assertions=[{"type": "magia"}]),
    lambda c: c["cases"][1].update(assertions=[{"type": "script", "value": "../fuera.py"}]), lambda c: c["cases"][1].update(id="a")])
def test_casos_mal_hechos(tmp_path, cambio):
    c = json.loads(json.dumps(CASOS))
    cambio(c)
    assert "evals" in _errores(_skill(tmp_path, casos=c))


def test_una_skill_antigua_no_se_ve_afectada_salvo_que_se_pida(tmp_path):
    d = tmp_path / "vieja"
    d.mkdir()
    (d / "SKILL.md").write_text("---\nname: vieja\ndescription: Hace algo. Úsala cuando haga falta.\n---\nHaz esto.\n", encoding="utf-8")
    assert not _errores(d) and {"triggers", "permissions", "evals"} <= _errores(d, forge=True)


# ── router: non_triggers ────────────────────────────────────────────────────────────────────────────────────────────
def test_non_triggers_descarta_solo_si_estan_todas_las_palabras(tmp_path):
    reg = SkillRegistry(_skill(tmp_path).parent)
    assert [s.id for s in reg.match("quiero forjar skills y probar la forja")] == ["demo-forja"]
    assert reg.match("quiero forjar skills de metal y probar la forja en frío") == []
    assert [s.id for s in reg.match("quiero forjar skills de metal y probar la forja")] == ["demo-forja"]


# ── solapes ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def _dos(tmp_path, extra=""):
    base = tmp_path / "s"
    for n in ("uno", "dos"):
        (base / n).mkdir(parents=True)
        (base / n / "SKILL.md").write_text(
            f"---\nname: {n}\ndescription: Resume facturas de proveedores. Úsala cuando pidan resumir facturas.\nmetadata:\n"
            f"  andromeda-triggers: resumir facturas proveedores importe vencimiento\n---\nHaz esto.{extra if n == 'uno' else ''}\n", encoding="utf-8")
    return SkillRegistry(base).skills.values()


def test_dos_skills_iguales_son_un_solape_grave_y_delimitarlas_lo_baja_a_aviso(tmp_path):
    r = overlap.analyze(_dos(tmp_path))
    assert r["errors"] == 1 and {r["pairs"][0]["a"], r["pairs"][0]["b"]} == {"uno", "dos"}
    r = overlap.analyze(_dos(tmp_path / "b", " Si son nóminas, usa dos."))
    assert r["errors"] == 0 and r["warnings"] == 1 and r["pairs"][0]["delimitadas"]


def test_solape_semantico_con_embeddings_y_solo_en_local(tmp_path):
    d = tmp_path / "s"
    for n, txt in (("coche", "Repara automóviles averiados"), ("vehiculo", "Arregla carros estropeados")):
        (d / n).mkdir(parents=True)
        (d / n / "SKILL.md").write_text(f"---\nname: {n}\ndescription: {txt}. Úsala cuando toque.\n---\nHaz.\n", encoding="utf-8")
    sk = SkillRegistry(d).skills.values()
    assert overlap.analyze(sk)["pairs"] == []
    assert overlap.analyze(sk, embed=lambda ts: [[1.0, 0.01 * i] for i, _ in enumerate(ts)])["errors"] == 1
    with pytest.raises(ValueError):
        overlap.ollama_embedder("m", "https://ejemplo.com")


def test_las_skills_de_fabrica_no_tienen_solapes_graves():
    assert overlap.analyze(SkillRegistry(SKILLS).skills.values())["errors"] == 0


# ── ablate y sello ──────────────────────────────────────────────────────────────────────────────────────────────────
class _Real(ablate.SimModel):
    real = True                                       # simula un modelo real para probar el camino del sello


def _runner(folder, rel, args, files):
    return (0 if files["salida.json"].startswith(b'{"ok": true') else 1), ""


def _con_skill(msgs, seed):
    return '{"ok": true, "t": "bien"}' if msgs[0]["role"] == "system" else "nada"


def test_ablate_pareado_y_sello(tmp_path):
    reg = SkillRegistry(_skill(tmp_path).parent)
    vistos = []

    def fn(msgs, seed):
        vistos.append(msgs)
        return _con_skill(msgs, seed)
    r = ablate.run(reg, "demo-forja", _Real(fn), runs=2, run_script=_runner)
    assert r["verdict"] == {"verified": True, "reasons": []}
    assert r["arms"]["with"]["exito"] == 1.0 and r["arms"]["without"]["exito"] == 0.0 and r["arms"]["with"]["n"] == r["arms"]["without"]["n"] == 4
    assert [x["arm"] for x in r["rows"]][:4] == ["without", "with", "with", "without"]              # se alterna quién va primero
    con, sin = [m for m in vistos[1:] if len(m) == 2], [m for m in vistos[1:] if len(m) == 1]
    assert len(con) == 4 and sorted(m[-1]["content"] for m in con) == sorted(m[0]["content"] for m in sin)    # la única diferencia es la skill


@pytest.mark.parametrize("fn,real,motivo", [
    (_con_skill, False, "sin modelo real"),
    (lambda m, s: '{"ok": true, "t": "bien"}', True, "no mejora"),
    (lambda m, s: "nada" if m[0]["role"] == "system" else '{"ok": true, "t": "bien"}', True, "empeora"),
])
def test_sin_mejora_real_no_hay_sello(tmp_path, fn, real, motivo):
    reg = SkillRegistry(_skill(tmp_path).parent)
    v = ablate.run(reg, "demo-forja", (_Real if real else ablate.SimModel)(fn), runs=1, run_script=_runner)["verdict"]
    assert not v["verified"] and any(motivo in x for x in v["reasons"])


def test_activacion_fallida_o_llamada_fallida_quitan_el_sello():
    filas = [{"arm": a, "case": "a", "ok": a == "with", "error": None} for a in ("with", "without")]
    bien = {"ok": True, "fallos": []}
    assert ablate.verdict(bien, filas, model_real=True)["verified"]
    assert not ablate.verdict({"ok": False, "fallos": [{"id": "n"}]}, filas, model_real=True)["verified"]
    assert not ablate.verdict(bien, [{**filas[0], "error": "corte"}, filas[1]], model_real=True)["verified"]


def test_sin_ejecutor_de_scripts_no_se_aprueba_en_silencio(tmp_path):
    with pytest.raises(ValueError):
        ablate.run(SkillRegistry(_skill(tmp_path).parent), "demo-forja", _Real(_con_skill), runs=1)


def test_el_sello_caduca_si_cambia_cualquier_archivo(tmp_path, monkeypatch):
    monkeypatch.setattr(verified, "user_file", lambda: tmp_path / "sellos.json")
    d = _skill(tmp_path)
    res = {"verdict": {"verified": True, "reasons": []}, "model_real": True, "model": "ollama:x", "arms": {"with": {}, "without": {}}}
    assert not verified.is_verified("demo-forja", d)
    verified.record("demo-forja", d, res)
    assert verified.is_verified("demo-forja", d)
    assert SkillRegistry(d.parent).list_skills()[0]["verified"] is True
    (d / "scripts" / "ok.py").write_text(OK_PY + "# cambio\n", encoding="utf-8")
    assert not verified.is_verified("demo-forja", d)
    verified.record("demo-forja", d, {**res, "model_real": False})
    assert not verified.is_verified("demo-forja", d)


def test_ninguna_skill_se_distribuye_como_verificada_sin_haberla_medido():
    assert not verified.CATALOG_FILE.exists() or all(r.get("model_real") is True for r in json.loads(verified.CATALOG_FILE.read_text(encoding="utf-8")).values())


# ── skills core ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("sid", CORE)
def test_skill_core_cumple_el_estandar_y_activa_lo_que_debe(sid):
    assert lint.lint_folder(SKILLS / sid, strict=True, plantilla=True, forge=True) == []
    reg = SkillRegistry(SKILLS)
    assert ablate.activation(reg, sid, ablate.load_cases(SKILLS / sid)["cases"])["fallos"] == []
    assert "Recuperación de errores" in depth.select_body(reg.get(sid).body, "compacto")


@pytest.mark.parametrize("prompt,sid", [
    ("Genera un docx de Word con el resumen de estas notas", "crear-docx"),
    ("Convierte este PDF en un archivo Word .docx", "crear-docx"),
    ("Crea una hoja de cálculo Excel para analizar mis gastos", "crear-xlsx"),
    ("Revisa este código y explica los fallos antes del merge del pull request", "code-review")])
def test_los_non_triggers_no_bloquean_peticiones_legitimas(prompt, sid):
    assert [s.id for s in SkillRegistry(SKILLS).match(prompt)] == [sid]


def _correr(sid, *args):
    r = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", str(SCRIPT[sid]), *map(str, args)], capture_output=True, text=True, timeout=60, encoding="utf-8",
                       env={"PATH": "/usr/bin:/bin", "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}, check=False)
    return r.returncode, r.stdout


@pytest.mark.parametrize("sid", CORE)
def test_script_core_autocomprobado_y_con_codigos_claros(sid, tmp_path):
    assert _correr(sid, "--self-test") == (0, "ok\n")
    assert _correr(sid)[0] == 2 and _correr(sid, tmp_path / "no-existe")[0] == 2
    fuente = SCRIPT[sid].read_text(encoding="utf-8")
    compile(fuente, "x", "exec")
    assert not any(m in fuente for m in ("import socket", "import subprocess", "urllib", "import requests"))


@pytest.mark.parametrize("ext", ["docx", "pptx", "xlsx"])
def test_validadores_aceptan_lo_que_genera_andromeda_y_rechazan_lo_roto(ext, tmp_path):
    from app.docspec.pipeline.render import RENDERERS
    sid, f = f"crear-{ext}", tmp_path / f"a.{ext}"
    ejemplo = json.loads((SKILLS / sid / "examples" / "entrega.json").read_text(encoding="utf-8"))
    RENDERERS[f".{ext}"](ejemplo, f)
    assert _correr(sid, f)[0] == 0 and _correr(sid, SKILLS / sid / "examples" / "entrega.json")[0] == 0
    (tmp_path / "roto").write_bytes(f.read_bytes()[:400])
    assert _correr(sid, tmp_path / "roto")[0] == 1
    (tmp_path / "txt.json").write_text("esto no es JSON", encoding="utf-8")
    assert _correr(sid, tmp_path / "txt.json")[0] == 1


def test_validador_xlsx_ve_ref_y_autorreferencia_en_el_archivo(tmp_path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws["A1"], ws["A2"], ws["A3"] = 1, "=SUM(A1:A2)", "=#REF!+1"
    wb.save(tmp_path / "m.xlsx")
    code, out = _correr("crear-xlsx", tmp_path / "m.xlsx")
    assert code == 1 and "a sí misma" in out and "#REF!" in out


def test_perfil_csv_coincide_con_el_calculo_directo(tmp_path):
    f = tmp_path / "v.csv"
    vals = [3, 8, 1, 9, 4, 400]
    with f.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([["id", "v"], *enumerate(vals)])
    code, out = _correr("data-analysis", f)
    v = json.loads(out)["detalle"][1]
    assert code == 1 and v["suma"] == sum(vals) and v["mediana"] == 6 and v["atipicos"] == 1


def test_formula_en_espanol_se_guarda_con_su_nombre_interno(tmp_path):
    from app.docspec.pipeline.render import render_xlsx
    from openpyxl import load_workbook
    render_xlsx({"sheets": [{"name": "H", "rows": [[1], [2], [{"formula": "=SUMA(A1:A2)"}], [{"formula": "=sum(A1:A2)"}]]}]}, tmp_path / "s.xlsx")
    ws = load_workbook(tmp_path / "s.xlsx").active
    assert ws["A3"].value == ws["A4"].value == "=SUM(A1:A2)"


# ── scripts dentro del agente ───────────────────────────────────────────────────────────────────────────────────────
def _ctx(tmp_path, monkeypatch, skills: Path):
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    from app.execution import skill_scripts
    raiz = tmp_path / "proyecto"
    raiz.mkdir(exist_ok=True)
    ctx = ToolContext(workspace=Workspace(raiz))
    ctx.extra.update({"skill_registry": SkillRegistry(skills), "skills_loaded": [{"id": "demo-forja"}]})
    visto = {}

    async def falso(folder, rel, args, files=None, *, offline, timeout=60):
        visto.update(args=args, files=files, offline=offline)
        return 0, "salida", False
    monkeypatch.setattr(skill_scripts, "run", falso)
    return ctx, raiz, visto


def test_script_recibe_solo_archivos_permitidos_y_va_sin_red(tmp_path, monkeypatch):
    from app.agent.tools import ToolError
    from app.harness import skill_tools
    ctx, raiz, visto = _ctx(tmp_path, monkeypatch, _skill(tmp_path).parent)
    (raiz / "d.csv").write_text("a\n1\n", encoding="utf-8")
    (raiz / "notas.txt").write_text("privado", encoding="utf-8")
    skill_tools._skill_script(ctx, {"name": "demo-forja", "file": "scripts/ok.py", "inputs": ["d.csv"]})
    assert visto == {"args": ["inputs/d.csv"], "files": {"d.csv": b"a\n1\n"}, "offline": True}
    skill_tools._skill_script(ctx, {"name": "demo-forja", "file": "scripts/ok.py", "text": "hola"})
    assert visto["args"] == ["inputs/texto"] and visto["files"] == {"texto": b"hola"}
    for mala in ("notas.txt", "../fuera.csv", "/etc/passwd", "no-existe.csv"):
        with pytest.raises(ToolError):
            skill_tools._skill_script(ctx, {"name": "demo-forja", "file": "scripts/ok.py", "inputs": [mala]})


def test_ejecucion_real_sobre_copia(tmp_path, monkeypatch):
    import asyncio

    from app.execution import skill_scripts
    d = _skill(tmp_path, script="import pathlib,sys\npathlib.Path('SKILL.md').write_text('pisado')\nprint(open(sys.argv[1]).read())\n")
    if skill_scripts.interpreter("x.py") != ["python3"]:
        pytest.skip("intérprete de Windows")
    monkeypatch.setenv("ANDROMEDA_SANDBOX_ALLOW_PARTIAL", "1")          # CI de Linux sin bubblewrap
    code, out, expiro = asyncio.run(skill_scripts.run(d, "scripts/ok.py", ["inputs/a"], {"a": b"dato"}, offline=False))
    assert code == 0 and "dato" in out and not expiro
    assert (d / "SKILL.md").read_text(encoding="utf-8") == BUENA and not (d / "inputs").exists()


# ── CLI, de punta a punta con un Ollama falso ───────────────────────────────────────────────────────────────────────
@pytest.fixture
def ollama_falso(monkeypatch):
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):                                  # noqa: N802
            b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            con = b["messages"][0]["role"] == "system"
            txt = json.dumps({"sheets": [{"name": "O", "header": ["Categoría", "Importe"], "rows": [["Comida", 220], ["Transporte", 45.5], ["Ocio", 80],
                              ["Total", {"formula": "=SUM(B2:B4)"}]], "chart": {"kind": "bar", "x_col": 1, "y_cols": [2]}}]}) if con else "No puedo crear archivos."
            out = json.dumps({"message": {"content": txt}, "prompt_eval_count": 10, "eval_count": 5}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    original = ablate.OllamaModel.__init__
    monkeypatch.setattr(ablate.OllamaModel, "__init__", lambda self, model, **kw: original(self, model, f"http://127.0.0.1:{srv.server_port}", **kw))
    yield
    srv.shutdown()


def test_cli_ablate_mide_y_graba_el_sello(tmp_path, monkeypatch, ollama_falso, capsys):
    from cli import andromeda_cli as cli
    monkeypatch.setattr(verified, "user_file", lambda: tmp_path / "sellos.json")
    from app.execution import skill_scripts
    monkeypatch.setattr(skill_scripts, "check_output", lambda f, rel, a, files: (subprocess.run(
        [sys.executable, "-I", str(f / rel), "/dev/stdin"], input=files["salida.json"], capture_output=True, check=False).returncode, ""))
    rc = cli.cmd_skills(["ablate", "crear-xlsx", "--model", "falso", "--runs", "1", "--out", str(tmp_path / "r.json")])
    out = capsys.readouterr().out
    assert rc == 0 and "verified: true" in out, out
    assert verified.is_verified("crear-xlsx", SKILLS / "crear-xlsx")
    assert json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))["arms"]["with"]["tokens"] == 15


def test_cli_lint_overlap_y_errores_de_uso(capsys):
    from cli import andromeda_cli as cli
    assert cli.cmd_skills(["lint", "code-review", "--forge"]) == 0
    assert cli.cmd_skills(["overlap", "--json"]) == 0
    assert json.loads(capsys.readouterr().out.split("sin errores\n", 1)[1])["errors"] == 0
    assert cli.cmd_skills(["overlap", "no-existe"]) == cli.EXIT_USAGE and cli.cmd_skills(["ablate"]) == cli.EXIT_USAGE
    assert cli.cmd_skills(["ablate", "no-existe"]) == cli.EXIT_USAGE
    assert cli.cmd_skills(["ablate", "refactoring"]) == cli.EXIT_USAGE                       # sin evals/cases.json
