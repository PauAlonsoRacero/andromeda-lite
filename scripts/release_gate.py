"""scripts/release_gate.py — puerta de lanzamiento (P52 §5 · P69 · REL-02): agrega las condiciones de salida de una release.

Cada condición termina en uno de cuatro estados y NINGUNO se rellena a mano:
  ok        se ejecutó (o hay evidencia verificable) y pasó.
  fail      se ejecutó y falló, o falta la evidencia: sin evidencia no hay verde.
  pending   no se puede ejecutar aquí (necesita Ollama): BLOQUEA salvo --allow-pending, y se imprime y se registra como pendiente.
  waived    exenta por una entrada de docs/releases/waivers.json PARA ESTA VERSIÓN: con id, chequeo, motivo, responsable, fecha de caducidad
            (y, opcional, versión en la que caduca) y condición de retirada. Se imprime, se registra y va a las notas.
No hay variable de entorno ni opción silenciosa que abra la puerta: lo único que exime es un archivo versionado y auditable. Una exención
incompleta, caducada, de otra versión o sobre un chequeo que no se puede eximir NO se aplica (y se avisa). Procedimiento: docs/releases/README-waivers.md.

Condiciones (id): suites (evaluaciones P52), regresiones (docs/STATE.md), ollama (calidad y tool calling con modelos reales),
  os (pruebas en tres sistemas, evidencia por sistema y por commit), seguridad (bandit sin medios/altos), dependencias (pip-audit y npm audit),
  visual (líneas base de diseño), presupuestos (tamaño del frontend y del contexto), documentacion (enlaces y versión coherentes),
  firmados (SHA256SUMS firmado y verificado, instaladores firmados).

Uso: python scripts/release_gate.py [--allow-pending] [--tag vX.Y.Z] [--sha COMMIT] [--evidence-dir DIR] [--release-dir DIR]
                                     [--report release-gate-report.json] [--notes-out notas-puerta.md] [--only id,id]
       python scripts/release_gate.py --verify-waivers [--waivers RUTA]     # solo valida el archivo de exenciones (código 1 si algo no vale)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess  # nosec B404 — órdenes fijas del propio repositorio
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))
sys.path.insert(0, str(RAIZ / "backend"))
SUITES = [("router (P24)", [sys.executable, "eval/routing_eval.py", "--ci"]),
          ("seguridad (P17)", [sys.executable, "eval/security/bench.py"]),
          ("memoria (P40)", [sys.executable, "eval/memory_eval.py", "--baseline", "eval/baselines/memory-eval.json", "--out", "/tmp/andromeda-gate"]),
          ("RAG (P19)", [sys.executable, "eval/rag/rag_eval.py"]),
          ("skills (P42)", [sys.executable, "cli/andromeda_cli.py", "skills", "lint", "--all", "--strict"]),
          ("plomería y seguridad del runner (P43)", [sys.executable, "-m", "eval.runner", "--suite", "plomeria,seguridad", "--ci", "--trials", "1"]),
          # AND-73 / AND-62: tests no debilitados (diffverify, solo lectura de git) y reglas de arquitectura. Fallan en cerrado (rc ≠ 0 = rojo).
          ("tests no debilitados (AND-73)", [sys.executable, "scripts/diffverify.py", "tests"]),
          ("reglas de arquitectura (AND-62)", [sys.executable, "scripts/arch_guard.py", "--check"]),
          ("esquemas de herramientas (AND-89)", [sys.executable, "scripts/schema_lint.py", "--check"])]
PENDIENTES_OLLAMA = ["calidad con juez (golden set)", "tool calling con modelos reales (P12)"]
SISTEMAS = ("linux", "macos", "windows")
WAIVERS = RAIZ / "docs" / "releases" / "waivers.json"
IDS = ["suites", "regresiones", "ollama", "os", "seguridad", "dependencias", "visual", "presupuestos", "documentacion", "firmados"]


def run(cmd: list[str], cwd: Path = RAIZ, timeout: int = 900, informe: bool = False) -> tuple[int, str]:
    """Ejecuta una orden fija. Con `informe`, la salida estándar entera (un JSON recortado no se puede leer). Un binario ausente o un tiempo agotado es un fallo (rc ≠ 0), nunca un éxito."""
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)  # nosec B603
        return r.returncode, r.stdout if informe and r.stdout.strip() else (r.stdout + r.stderr)[-4000:]
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, f"no se pudo ejecutar {cmd[0]}: {e}"


def regresiones_abiertas() -> list[str]:
    """Filas cuyo ESTADO (5.ª columna) empieza por «Regresión» (el título de P69 no cuenta)."""
    estado = RAIZ / "docs" / "STATE.md"          # registro interno: no se publica; si está, manda
    if not estado.is_file():
        return []
    st = estado.read_text(encoding="utf-8")
    out = []
    for ln in st.splitlines():
        celdas = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(celdas) >= 4 and re.match(r"^(Regresión|Regression)\b", celdas[3], re.I):
            out.append(ln)
    return out


# ── condiciones: cada una devuelve (estado, motivo) ──────────────────────────
def c_suites(ctx):
    fallos = []
    for nombre, cmd in SUITES:
        rc, _ = run(cmd)
        print(("  ✓ " if rc == 0 else "  ✗ ") + nombre)
        if rc:
            fallos.append(nombre)
    return ("fail", "suites en rojo: " + ", ".join(fallos)) if fallos else ("ok", f"{len(SUITES)} suites verdes")


def c_regresiones(ctx):
    reg = regresiones_abiertas()
    return ("fail", f"{len(reg)} regresión(es) abierta(s) en docs/STATE.md: " + reg[0].strip()[:100]) if reg else ("ok", "0 regresiones abiertas")


def c_ollama(ctx):
    return ("pending", "necesita Ollama y modelos reales (no se ejecuta aquí): " + "; ".join(PENDIENTES_OLLAMA))


def c_os(ctx):
    d = ctx.get("evidence_dir")
    if not d:
        return "fail", "sin --evidence-dir: no hay evidencia de las pruebas en los tres sistemas"
    malos = []
    sha = ctx.get("sha")
    for so in SISTEMAS:
        f = Path(d) / f"tests-{so}.json"
        try:
            e = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            malos.append(f"{so}: sin evidencia (el job de pruebas no terminó en verde)")
            continue
        if not isinstance(e, dict) or e.get("os") != so:
            malos.append(f"{so}: sistema incorrecto o evidencia mal formada")
        elif e.get("result") != "success":
            malos.append(f"{so}: resultado «{e.get('result')}»")
        elif not isinstance(e.get("sha"), str) or not e["sha"].strip():
            malos.append(f"{so}: falta el commit de las pruebas")
        elif sha and e["sha"] != sha:
            malos.append(f"{so}: la evidencia es de otro commit ({str(e.get('sha'))[:8]})")
        else:
            sha = e["sha"]
    return ("fail", "; ".join(malos)) if malos else ("ok", "pruebas en verde en " + ", ".join(SISTEMAS) + (f" para {ctx['sha'][:8]}" if ctx.get("sha") else ""))


def c_seguridad(ctx):
    rc, out = run([sys.executable, "-m", "bandit", "-r", "backend/app", "-f", "json", "-q"], timeout=600, informe=True)
    try:
        res = json.loads(out[out.index("{"):out.rindex("}") + 1])["results"]
    except (ValueError, KeyError):
        return "fail", "bandit no produjo un informe legible (no se da por bueno): " + out.strip()[-120:]
    graves = [r for r in res if r.get("issue_severity") in ("HIGH", "MEDIUM")]
    return ("fail", f"{len(graves)} hallazgo(s) medios/altos de bandit, p. ej. {graves[0]['filename']}:{graves[0]['line_number']}") if graves else ("ok", "bandit: 0 medios/altos")


# Avisos sin versión corregida que NO alcanzan a Andromeda. Uno a uno, con motivo; se quitan al salir el arreglo (mismo valor en ci.yml).
VULNS_NO_ALCANZABLES = {"GHSA-rr9w-vmjp-9cg9": "Pillow: solo ImageMath, que Andromeda no usa (lo comprueba tests/test_v10_rel02_puerta.py)"}


def c_dependencias(ctx):
    for f in ("server-linux", "desktop-linux", "desktop-windows", "desktop-macos"):
        rc, out = run([sys.executable, "-m", "pip_audit", "-r", f"backend/locks/{f}.txt", "--no-deps", "--disable-pip", "--require-hashes",
                       *(x for v in VULNS_NO_ALCANZABLES for x in ("--ignore-vuln", v))], timeout=600)
        if rc:
            return "fail", f"pip-audit sobre {f}.txt: " + out.strip().splitlines()[-1][:140] if out.strip() else f"pip-audit sobre {f}.txt falló"
    rc, out = run(["npm", "audit", "--omit=dev", "--audit-level=high"], cwd=RAIZ / "frontend", timeout=300)
    if rc:
        return "fail", "npm audit (alto o superior, o sin red): " + (out.strip().splitlines() or ["sin salida"])[-1][:140]
    return "ok", "pip-audit (4 locks) y npm audit sin altos; sin arreglo publicado y no alcanzables: " + ", ".join(VULNS_NO_ALCANZABLES)


def c_visual(ctx):
    for cmd in ([sys.executable, "scripts/design_freeze.py", "--check"], [sys.executable, "-m", "pytest", "-q", "tests/test_v10_vis01_diseno12.py"]):
        rc, out = run(cmd, timeout=600)
        if rc:
            return "fail", f"{' '.join(cmd[-2:])}: " + (out.strip().splitlines() or ["falló"])[-1][:140]
    return "ok", "diseño congelado y líneas base de 1.0/1.1 intactas"


def c_presupuestos(ctx):
    rc, out = run([sys.executable, "-m", "pytest", "-q", "tests/test_v10_vis11_i18n.py", "tests/test_v10_har02_contexto.py"], timeout=600)
    return ("fail", "presupuestos de tamaño o de contexto: " + (out.strip().splitlines() or ["falló"])[-1][:140]) if rc else ("ok", "presupuestos de tamaño (idioma, primer pintado) y de contexto")


def c_documentacion(ctx):
    import check_docs
    problemas = check_docs.comprobar_enlaces() + check_docs.coherencia_version()
    if ctx.get("tag"):
        v = (RAIZ / "VERSION").read_text(encoding="utf-8").strip()
        if ctx["tag"].lstrip("v") != v:
            problemas.append(f"la etiqueta {ctx['tag']} no coincide con VERSION ({v})")
    return ("fail", f"{len(problemas)} problema(s) de documentación: " + problemas[0][:140]) if problemas else ("ok", "enlaces, imágenes y versión coherentes")


def c_firmados(ctx):
    d = ctx.get("release_dir")
    if not d or not Path(d).is_dir():
        return "fail", "sin --release-dir: no hay artefactos que comprobar"
    import release_artifacts as ra
    problemas = ra.verificar(Path(d), require_signature=True)
    try:
        s = json.loads((Path(d) / "release-status.json").read_text(encoding="utf-8")).get("signing", {})
    except (OSError, ValueError):
        s = {}
    for so in ("windows", "macos"):
        if s.get(so) != "signed":
            problemas.append(f"el instalador de {so} no está firmado")
    return ("fail", "; ".join(problemas)[:300]) if problemas else ("ok", "SHA256SUMS firmado y verificado; instaladores de Windows y macOS firmados")


CONDICIONES = {"suites": ("Suites de evaluación", c_suites), "regresiones": ("Regresiones abiertas", c_regresiones),
               "ollama": ("Calidad y tool calling con modelos reales", c_ollama), "os": ("Pruebas en tres sistemas", c_os),
               "seguridad": ("Seguridad sin medios/altos", c_seguridad), "dependencias": ("Auditoría de dependencias", c_dependencias),
               "visual": ("Líneas base visuales", c_visual), "presupuestos": ("Presupuestos", c_presupuestos),
               "documentacion": ("Documentación coherente", c_documentacion), "firmados": ("Artefactos firmados", c_firmados)}


# Chequeos que NUNCA se pueden eximir: son del propio código, no de un recurso externo que falte (certificados, Ollama).
NO_EXIMIBLES = {"seguridad": "es una comprobación del código, no de un recurso externo", "regresiones": "una regresión abierta se corrige o se retira de STATE.md"}
CAMPOS_EXENCION = ("id", "check", "version", "reason", "owner", "created", "expires", "removal_condition")
MAX_DIAS_EXENCION = 180      # una exención es temporal: no puede caducar más de ~6 meses después de crearse
MIN_MOTIVO = 20
AVISO_DIAS = 30              # avisa cuando faltan menos de estos días para que caduque


def _ver(v: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", str(v).strip())
    return tuple(int(x) for x in m.groups()) if m else None


def _fecha(v) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(v))
    except ValueError:
        return None


def validar_exencion(w, version: str, hoy: dt.date) -> tuple[dict | None, list[str], list[str]]:
    """Valida UNA exención para `version`. Devuelve (exención normalizada o None, errores, avisos). Con algún error NO se aplica."""
    if not isinstance(w, dict):
        return None, ["entrada que no es un objeto JSON"], []
    nombre = str(w.get("id") or w.get("check") or "?")
    err: list[str] = []
    falta = [c for c in CAMPOS_EXENCION if not str(w.get(c, "")).strip()]
    if falta:
        err.append("faltan campos: " + ", ".join(falta))
    chequeo = str(w.get("check", "")).strip()
    if chequeo and chequeo not in CONDICIONES:
        err.append(f"chequeo «{chequeo}» desconocido")
    elif chequeo in NO_EXIMIBLES:
        err.append(f"el chequeo «{chequeo}» no se puede eximir ({NO_EXIMIBLES[chequeo]})")
    if str(w.get("version", "")).strip() and str(w["version"]).strip() != version:
        err.append(f"es de la versión {w['version']} y no de {version}")
    if str(w.get("reason", "")).strip() and len(str(w["reason"]).strip()) < MIN_MOTIVO:
        err.append(f"el motivo es demasiado corto (mínimo {MIN_MOTIVO} caracteres)")
    avisos: list[str] = []
    creada = _fecha(w.get("created")) if str(w.get("created", "")).strip() else None
    caduca = _fecha(w.get("expires")) if str(w.get("expires", "")).strip() else None
    if str(w.get("created", "")).strip() and creada is None:
        err.append("«created» no es una fecha AAAA-MM-DD")
    if str(w.get("expires", "")).strip() and caduca is None:
        err.append("«expires» no es una fecha AAAA-MM-DD")
    if caduca is not None:
        if caduca < hoy:
            err.append(f"CADUCADA el {caduca.isoformat()}")
        elif (caduca - hoy).days <= AVISO_DIAS:
            avisos.append(f"exención «{nombre}»: caduca en {(caduca - hoy).days} día(s) ({caduca.isoformat()})")
        if creada is not None:
            if caduca <= creada:
                err.append("«expires» debe ser posterior a «created»")
            elif (caduca - creada).days > MAX_DIAS_EXENCION:
                err.append(f"caduca a más de {MAX_DIAS_EXENCION} días de su creación: una exención es temporal")
    if creada is not None and creada > hoy:
        err.append("«created» está en el futuro")
    tope = str(w.get("expires_at_version", "")).strip()
    if tope:
        if _ver(tope) is None or _ver(version) is None:
            err.append("«expires_at_version» no es X.Y.Z")
        elif _ver(version) >= _ver(tope):
            err.append(f"CADUCADA: ya no vale desde la versión {tope}")
    if err:
        return None, err, avisos
    return {k: (str(w[k]).strip() if k in w else "") for k in (*CAMPOS_EXENCION, "expires_at_version")}, [], avisos


def cargar_exenciones(version: str, ruta: Path = WAIVERS, hoy: dt.date | None = None) -> tuple[dict[str, dict], list[str]]:
    """Exenciones que valen para ESTA versión y HOY. Devuelve (chequeo → exención validada, avisos). Una exención incompleta, sin motivo ni
    responsable, caduca, de otra versión, de un chequeo desconocido o no eximible, o con id repetido NO se aplica y se avisa por escrito."""
    hoy = hoy or dt.datetime.now(dt.timezone.utc).date()
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8")).get("waivers", [])
    except OSError:
        return {}, []
    except (ValueError, AttributeError):
        return {}, [f"{ruta.name} no es JSON válido: no se aplica ninguna exención"]
    if not isinstance(datos, list):
        return {}, [f"{ruta.name}: «waivers» debe ser una lista: no se aplica ninguna exención"]
    ok: dict[str, dict] = {}
    avisos: list[str] = []
    ids: set[str] = set()
    for w in datos:
        norm, errores, av = validar_exencion(w, version, hoy)
        avisos += av
        ident = str(w.get("id", "")).strip() if isinstance(w, dict) else ""
        if ident and ident in ids:
            errores = errores + [f"id «{ident}» repetido"]
            norm = None
        ids.add(ident)
        if norm is not None and norm["check"] in ok:
            errores = errores + [f"segunda exención del chequeo «{norm['check']}»"]
            norm = None
        if norm is None:
            avisos.append(f"exención «{ident or '?'}» NO se aplica: " + "; ".join(errores))
        else:
            ok[norm["check"]] = norm
    return ok, avisos


def descripcion_exencion(w: dict) -> str:
    tope = f", o desde la versión {w['expires_at_version']}" if w.get("expires_at_version") else ""
    return (f"{w['id']}: {w['reason']} · responsable: {w['owner']} · caduca el {w['expires']}{tope} · se retira cuando: {w['removal_condition']}")


def evaluar(ctx: dict, ids: list[str] | None = None) -> list[dict]:
    version = (RAIZ / "VERSION").read_text(encoding="utf-8").strip()
    hoy = ctx.get("today")
    exentas, avisos = cargar_exenciones(version, Path(ctx.get("waivers") or WAIVERS), dt.date.fromisoformat(hoy) if hoy else None)
    for a in avisos:
        print("⚠ " + a)
    out = []
    for i in ids or IDS:
        nombre, fn = CONDICIONES[i]
        t0 = time.time()
        estado, motivo = fn(ctx)
        if estado == "pending" and ctx.get("allow_pending"):
            motivo = "PENDIENTE aceptado con --allow-pending: " + motivo
        elif estado != "ok" and i in exentas:
            estado, motivo = "waived", f"EXENTA ({descripcion_exencion(exentas[i])}). Resultado real: {motivo}"
        elif estado == "ok" and i in exentas:
            motivo += f" (la exención {exentas[i]['id']} ya no hace falta: retírala de docs/releases/waivers.json)"
        fila = {"id": i, "nombre": nombre, "estado": estado, "motivo": motivo, "segundos": round(time.time() - t0, 1)}
        if estado == "waived":
            fila["exencion"] = {k: exentas[i][k] for k in (*CAMPOS_EXENCION, "expires_at_version") if exentas[i].get(k)}
        out.append(fila)
    return out


def abierta(res: list[dict], allow_pending: bool = False) -> bool:
    return all(r["estado"] in ("ok", "waived") or (r["estado"] == "pending" and allow_pending) for r in res)


def notas(res: list[dict]) -> str:
    """Texto para las notas de la release: lo exento y lo pendiente no se esconde."""
    lineas = [f"- **{r['nombre']}**: {r['motivo']}" for r in res if r["estado"] in ("waived", "pending")]
    return ("\n### Condiciones de lanzamiento no cumplidas del todo\n" + "\n".join(lineas) + "\n") if lineas else ""


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--allow-pending", action="store_true", help="acepta (y registra) lo pendiente de Ollama; no exime nada más")
    p.add_argument("--tag")
    p.add_argument("--sha")
    p.add_argument("--evidence-dir")
    p.add_argument("--release-dir")
    p.add_argument("--waivers")
    p.add_argument("--report", default="release-gate-report.json")
    p.add_argument("--notes-out")
    p.add_argument("--only", help="ids separados por comas (por defecto, todas)")
    p.add_argument("--verify-waivers", action="store_true", help="solo valida docs/releases/waivers.json para VERSION (código 1 si alguna entrada no vale)")
    a = p.parse_args(argv)
    if a.verify_waivers:
        version = (RAIZ / "VERSION").read_text(encoding="utf-8").strip()
        ruta = Path(a.waivers or WAIVERS)
        ok, avisos = cargar_exenciones(version, ruta)
        for x in avisos:
            print("⚠ " + x)
        for w in ok.values():
            print("≈ " + descripcion_exencion(w))
        print(f"EXENCIONES: {len(ok)} válida(s) para {version}, {sum('NO se aplica' in x for x in avisos)} rechazada(s)")
        return 1 if any("NO se aplica" in x or "no es JSON" in x or "debe ser una lista" in x for x in avisos) else 0
    ids = [x for x in (a.only or "").split(",") if x] or None
    if ids and (mal := [x for x in ids if x not in CONDICIONES]):
        p.error("condición desconocida: " + ", ".join(mal))
    res = evaluar(vars(a), ids)
    marca = {"ok": "✓", "fail": "✗", "pending": "…", "waived": "≈"}
    for r in res:
        print(f"{marca[r['estado']]} {r['nombre']} [{r['estado']}]: {r['motivo']}")
    ok = abierta(res, a.allow_pending)
    version = (RAIZ / "VERSION").read_text(encoding="utf-8").strip()
    Path(a.report).write_text(json.dumps({"version": version, "tag": a.tag, "sha": a.sha, "fecha": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                          "puerta": "abierta" if ok else "cerrada", "condiciones": res}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if a.notes_out:
        Path(a.notes_out).write_text(notas(res), encoding="utf-8")
    print("PUERTA: " + ("abierta" if ok else "CERRADA") + f" (informe: {a.report})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
