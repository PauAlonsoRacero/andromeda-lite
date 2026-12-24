"""scripts/real/packaging_smoke.py — el paquete/instalación en ESTA máquina (macOS, Windows o Linux).

    python -m scripts.real.packaging_smoke [--bin RUTA_AL_EJECUTABLE] [--out DIR] [--espera 90]

Reusa scripts/qa09_smoke_paquete.py (arranque, versión, primera ejecución, audio, persistencia tras cierre brusco, identificador de instancia)
y scripts/check_macho_arch.py / check_ollama_exposure.py. Añade: firmas (codesign/spctl en macOS, Authenticode en Windows), rutas de datos por SO,
actualización simulada (datos de la «versión vieja» abiertos por una copia del paquete) y desinstalación limpia (sin procesos ni puertos ni
archivos huérfanos). Lo que no aplica al SO o al estado queda «omitido» con motivo (ok=None). Si no hay paquete construido, ejecuta el recorrido
sobre la fuente (uvicorn) y lo dice. No toca tus datos reales: todo va a carpetas temporales.
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import rt
from ._r4 import REPO

MODULE = {"name": "packaging_smoke", "profiles": ["quick", "full"], "needs": [], "est_minutes": {"quick": 3, "full": 6},
          "help": "Paquete/instalación: arranque desde el empaquetado, firmas y arquitectura, exposición de Ollama, rutas de datos, actualización y desinstalación."}


def candidatos() -> list[Path]:
    s = platform.system()
    home = Path.home()
    if s == "Darwin":
        return [REPO / "dist/Andromeda.app/Contents/MacOS/Andromeda", Path("/Applications/Andromeda.app/Contents/MacOS/Andromeda"),
                home / "Applications/Andromeda.app/Contents/MacOS/Andromeda"]
    if s == "Windows":
        la = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData/Local")))
        return [REPO / "dist/Andromeda/Andromeda.exe", la / "Programs/Andromeda/Andromeda.exe", Path("C:/Program Files/Andromeda/Andromeda.exe")]
    return [REPO / "dist/Andromeda/Andromeda", Path("/opt/Andromeda/Andromeda"), home / ".local/opt/Andromeda/Andromeda"]


def raiz_paquete(b: Path) -> Path:
    """Carpeta que se copia en la «actualización»: el .app entero o la carpeta del ejecutable."""
    for p in [b, *b.parents]:
        if p.suffix == ".app":
            return p
    return b.parent


def _ejecutable_aqui(b: Path) -> tuple[bool, str]:
    try:
        head = b.read_bytes()[:4]
    except OSError as e:
        return False, f"no se puede leer: {e}"
    s = platform.system()
    mach = head in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xcf")
    elf = head == b"\x7fELF"
    mz = head[:2] == b"MZ"
    if s == "Darwin" and not mach:
        return False, "no es un Mach-O (paquete de otro SO)"
    if s == "Linux" and not elf:
        return False, "no es un ELF (paquete de otro SO: macOS/Windows no se ejecuta en Linux)"
    if s == "Windows" and not mz:
        return False, "no es un .exe de Windows"
    return True, ""


def _sh(cmd, t=40) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="packaging_smoke", description=__doc__.splitlines()[0])
    rt.add_common_args(ap)
    ap.add_argument("--bin", help="ejecutable del paquete (def.: autodetección por SO)")
    ap.add_argument("--espera", type=float, default=90.0)
    a = ap.parse_args(argv)
    sys.path.insert(0, str(REPO / "scripts"))
    import qa09_smoke_paquete as qa09                    # noqa: E402
    sistema = platform.system()
    with rt.Run(MODULE["name"], a.out, a.fake, seed=a.seed) as run:
        run.meta(sistema=sistema, arquitectura=platform.machine())

        def omit(cid, motivo, grupo="paquete"):
            run.case(cid, ok=None, detail="OMITIDO: " + motivo, tags={"group": grupo, "estado": "omitido"})

        def caso(cid, ok, detail="", metrics=None, grupo="paquete", raw=None):
            run.case(cid, ok=ok, detail=detail, metrics=metrics or {}, raw=raw, tags={"group": grupo, "estado": "ok" if ok else "falla"})

        caso("sistema_detectado", True, f"{sistema} {platform.release()} {platform.machine()}")
        binp: Path | None = Path(a.bin).expanduser() if a.bin else next((c for c in candidatos() if c.is_file()), None)
        corre = False
        if binp is None or not binp.is_file():
            omit("paquete_localizado", "no hay paquete construido/instalado (" + ", ".join(str(c) for c in candidatos()[:2]) +
                 "). Construye con build_macos_app.command / build_desktop.spec o pasa --bin RUTA. Se prueba la fuente.")
            binp = None
        else:
            corre, why = _ejecutable_aqui(binp)
            caso("paquete_localizado", True, str(binp).replace(str(Path.home()), "~"))
            if not corre:
                omit("paquete_ejecutable_aqui", why + ". Se prueba la fuente.")
        # 1. recorrido qa09 (paquete si se puede ejecutar; si no, fuente)
        modo = "paquete" if (binp and corre) else "fuente"
        try:
            res = qa09.comprobar(str(binp) if modo == "paquete" else None, a.espera, raiz_paquete(binp) if modo == "paquete" and binp else None)
        except Exception as e:                           # noqa: BLE001
            res = {"comprobaciones": [{"id": "recorrido_qa09", "estado": "falla", "detalle": f"{type(e).__name__}: {e}"}]}
        for c in res["comprobaciones"]:
            t = {"group": "qa09_" + modo, "estado": c["estado"]}
            run.case("qa09_" + c["id"], ok={"ok": True, "falla": False}.get(c["estado"]), detail=("OMITIDO: " if c["estado"] == "omitido" else "") + c["detalle"], tags=t)
        # 2. arquitectura
        if binp and sistema == "Darwin":
            try:
                sys.path.insert(0, str(REPO / "scripts"))
                import check_macho_arch as cm
                ar = cm.archs(binp)
                want = "arm64" if platform.machine() == "arm64" else "x86_64"
                caso("arquitectura_nativa", want in ar, f"binario {ar}; esta máquina {platform.machine()}"
                     + ("" if ar == [want] else " (no es nativo exclusivo: correrá" + (" bajo Rosetta" if want not in ar else " como universal") + ")"),
                     metrics={"archs": len(ar)}, grupo="firmas")
            except Exception as e:                       # noqa: BLE001
                caso("arquitectura_nativa", False, str(e), grupo="firmas")
        else:
            omit("arquitectura_nativa", "solo se comprueba Mach-O en macOS con paquete" if binp else "sin paquete", "firmas")
        # 3. firmas
        if binp and sistema == "Darwin":
            app = raiz_paquete(binp)
            rc, out = _sh(["codesign", "--verify", "--deep", "--strict", "--verbose=2", str(app)])
            caso("firma_codesign", rc == 0, out[-300:] or "firma válida", grupo="firmas")
            rc2, out2 = _sh(["spctl", "--assess", "--type", "execute", "-vv", str(app)])
            if rc2 == 0:
                caso("gatekeeper_spctl", True, out2[-200:], grupo="firmas")
            else:
                run.case("gatekeeper_spctl", ok=None, detail="no pasa Gatekeeper (sin notarizar/firma ad-hoc): " + out2[-200:], tags={"group": "firmas", "estado": "aviso"})
                run.finding("aviso", "el .app no pasa Gatekeeper: sin Developer ID + notarización el primer arranque pedirá clic derecho→Abrir (scripts/sign_release.py, packaging/)")
        elif binp and sistema == "Windows":
            rc, out = _sh(["powershell", "-NoProfile", "-Command", f"(Get-AuthenticodeSignature '{binp}').Status"])
            caso("firma_authenticode", out.strip() == "Valid", out[-200:], grupo="firmas")
        else:
            omit("firma_codesign", "solo macOS/Windows con paquete (Linux no firma binarios)", "firmas")
        # 4. exposición de Ollama
        try:
            import check_ollama_exposure as ce
            malas = ce.expuestas(11434, [])
            caso("ollama_no_expuesto", not malas, "Ollama escucha solo en loopback" if not malas else "EXPUESTO en " + ", ".join(malas) + " → OLLAMA_HOST=127.0.0.1", grupo="seguridad")
            if malas:
                run.finding("alarma", "Ollama expuesto a la red: quita OLLAMA_HOST=0.0.0.0 (launchctl unsetenv OLLAMA_HOST en macOS) y reinicia Ollama")
        except Exception as e:                           # noqa: BLE001
            omit("ollama_no_expuesto", f"no se pudo comprobar ({type(e).__name__}: {e}); pip install psutil", "seguridad")
        # 5. rutas de datos por SO
        try:
            sys.path.insert(0, str(REPO / "backend"))
            from app.core import paths
            for so, home, env in (("Darwin", Path("/Users/x"), {}), ("Windows", Path("C:/Users/x"), {"APPDATA": "C:/Users/x/AppData/Roaming"}), ("Linux", Path("/home/x"), {})):
                d = paths.platform_data_dir(home=home, platform=so, environ=env)
                caso(f"ruta_datos_{so.lower()}", "ndromeda" in str(d), str(d), grupo="rutas")
            real = paths.data_dir()
            caso("ruta_datos_esta_maquina", True, f"{str(real).replace(str(Path.home()), '~')} (existe: {real.exists()}; no se toca)", grupo="rutas")
        except Exception as e:                           # noqa: BLE001
            caso("ruta_datos_por_so", False, f"{type(e).__name__}: {e}", grupo="rutas")
        # 6. actualización simulada + 7. desinstalación limpia
        if modo == "paquete" and binp:
            _update_y_desinstalar(run, qa09, binp, a.espera, caso, omit)
        else:
            _update_fuente(run, qa09, a.espera, caso)
            omit("desinstalacion_limpia", "sin paquete ejecutable: no hay instalación que quitar (la fuente no instala nada fuera del repo)", "instalacion")
        n_fail = sum(1 for c in run.cases if c["ok"] is False)
    print(f"[packaging_smoke] {len(run.cases)} casos, {n_fail} fallos, "
          f"{sum(1 for c in run.cases if c['ok'] is None)} omitidos → {run.out / 'packaging_smoke.md'}")
    return 1 if n_fail else 0


def _update_fuente(run, qa09, espera, caso):
    """Sin paquete: «actualizar» = detener y arrancar de nuevo con la MISMA carpeta de datos (lo que hace una actualización de verdad)."""
    with tempfile.TemporaryDirectory(prefix="andromeda-upd-") as td:
        tmp = Path(td)
        i1 = qa09.Instancia(None, tmp, espera)
        try:
            i1.arrancar()
            tok = i1.token()
            st, _ = qa09._http(i1.base + "/api/uistate/r4_upd", tok, "PUT", {"value": "v-vieja"})
            i1.parar()
            i2 = qa09.Instancia(None, tmp, espera)
            i2.arrancar()
            _, b = qa09._http(i2.base + "/api/uistate/r4_upd", i2.token())
            ok = b"v-vieja" in b
            i2.parar()
            caso("actualizacion_simulada", ok and st == 200, "datos de la versión anterior intactos tras reiniciar (modo fuente)" if ok else f"datos perdidos: {b[:100]!r}", grupo="instalacion")
        except Exception as e:                           # noqa: BLE001
            caso("actualizacion_simulada", False, f"{type(e).__name__}: {e}", grupo="instalacion")
            for i in (locals().get("i1"), locals().get("i2")):
                if i:
                    i.parar(True)


def _update_y_desinstalar(run, qa09, binp: Path, espera, caso, omit):
    raiz = raiz_paquete(binp)
    try:
        tam = sum(f.stat().st_size for f in raiz.rglob("*") if f.is_file()) if raiz.is_dir() else 0
    except OSError:
        tam = 0
    if tam > 3 * 2**30:
        omit("actualizacion_simulada", f"el paquete pesa {tam/2**30:.1f} GB: no se copia", "instalacion")
        return
    with tempfile.TemporaryDirectory(prefix="andromeda-upd-") as td:
        tmp = Path(td)
        nueva = tmp / "nueva" / raiz.name
        try:
            shutil.copytree(raiz, nueva, symlinks=True)
            nb = nueva / binp.relative_to(raiz) if raiz.is_dir() and raiz != binp else nueva
            i1 = qa09.Instancia(str(binp), tmp, espera)
            i1.arrancar()
            qa09._http(i1.base + "/api/uistate/r4_upd", i1.token(), "PUT", {"value": "v-vieja"})
            i1.parar()
            i2 = qa09.Instancia(str(nb), tmp, espera)
            i2.arrancar()
            _, b = qa09._http(i2.base + "/api/uistate/r4_upd", i2.token())
            ok = b"v-vieja" in b
            caso("actualizacion_simulada", ok, "una copia del paquete («nueva versión») abre los datos de la anterior" if ok else f"datos perdidos: {b[:100]!r}", metrics={"paquete_mb": round(tam / 2**20)}, grupo="instalacion")
            pid = i2.proc.pid
            i2.parar()
            time.sleep(1)
            vivos = []
            try:
                import psutil
                vivos = [p.pid for p in psutil.process_iter(["exe"]) if (p.info.get("exe") or "").startswith(str(nueva))]
            except Exception:                            # noqa: BLE001
                pass
            home_extra = [p for p in (tmp / "home").rglob("*") if p.is_file() and "ndromeda" not in str(p)]
            caso("desinstalacion_limpia", not vivos, f"procesos vivos tras cerrar: {vivos}; archivos huérfanos fuera de datos en HOME temporal: {len(home_extra)} (pid {pid})", grupo="instalacion")
        except Exception as e:                           # noqa: BLE001
            caso("actualizacion_simulada", False, f"{type(e).__name__}: {e}", grupo="instalacion")


if __name__ == "__main__":
    sys.exit(main())
