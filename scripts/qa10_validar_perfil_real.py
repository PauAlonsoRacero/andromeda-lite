#!/usr/bin/env python3
"""qa10_validar_perfil_real.py — QA-10: valida la migración desde un perfil 1.1 REAL sin tocarlo y sin sacar datos personales.

  1. Cierra Andromeda y COPIA tu carpeta de datos (macOS: ~/Library/Application Support/Andromeda; Linux: ~/.local/share/Andromeda
     o ~/.andromeda; Windows: %APPDATA%\\Andromeda) a un sitio aparte. Este script no abre nunca la original.
  2. python scripts/qa10_validar_perfil_real.py <copia> [--informe informe_qa10] [--arranques 3]
  3. Mira `informe_qa10.md` (y `.json`): solo contiene recuentos, versiones de esquema, tiempos y OK/FALLO. Nada de títulos, mensajes,
     recuerdos, nombres de archivos ajenos ni rutas. Es seguro pegarlo en una incidencia.

Qué hace: copia lo que no es secreto a una carpeta temporal propia (los archivos `mcp_secrets*`, `credentials*`, `security*`,
`cloud_session*` no se copian), anota los recuentos de antes, arranca la app REAL (`create_app`) sobre esa copia N veces en un proceso
aparte (entorno mínimo, sin heredar el tuyo) y compara: conversaciones y mensajes conservados con el mismo contenido (por huella,
sin mostrar texto), recuerdos, versiones de esquema, copias previas, modo de solo lectura. Comprueba que la carpeta que le diste
quedó byte a byte igual (huella de cada archivo antes y después). Códigos de salida: 0 todo bien · 1 hallazgos · 2 uso/entrada.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NO_COPIAR = re.compile(r"^(mcp_secrets|credentials|security|cloud_session)", re.I)
CLAVE_CONOCIDA = re.compile(r"^andromeda_[a-z0-9_]{1,60}$")
CONV_KEY = "andromeda_conversations"


def _h(texto: str) -> str:
    return hashlib.sha256((texto or "").encode("utf-8", "replace")).hexdigest()[:16]


def huella_arbol(carpeta: Path) -> dict[str, str]:
    """{ruta relativa: sha256} de todos los archivos. Solo para comparar antes/después (no se publica)."""
    out = {}
    for p in sorted(Path(carpeta).rglob("*")):
        if p.is_file():
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for bloque in iter(lambda: f.read(1 << 20), b""):
                    h.update(bloque)
            out[p.relative_to(carpeta).as_posix()] = h.hexdigest()
    return out


def copiar_sin_secretos(origen: Path, destino: Path) -> int:
    n = 0
    for p in sorted(Path(origen).rglob("*")):
        rel = p.relative_to(origen)
        if p.is_dir() or any(NO_COPIAR.match(part) for part in rel.parts) or "backups" in rel.parts[:1]:
            continue
        d = destino / rel
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, d)
        n += 1
    return n


def _user_version(db: Path) -> int | None:
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)  # open_db-ok (solo lectura sobre la copia)
        try:
            return c.execute("PRAGMA user_version").fetchone()[0]
        finally:
            c.close()
    except sqlite3.Error:
        return None


def _filas(db: Path, tabla: str) -> int | None:
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)  # open_db-ok
        try:
            return c.execute(f'SELECT COUNT(*) FROM "{tabla}"').fetchone()[0]
        finally:
            c.close()
    except sqlite3.Error:
        return None


def _cubeta(n: int) -> str:
    for tope in (0, 1, 10, 100, 1000, 10000, 100000):
        if n <= tope:
            return f"<={tope}"
    return ">100000"


def foto_antes(d: Path) -> dict:
    """Recuentos y huellas de la copia ANTES de arrancar (sin textos)."""
    r: dict = {"ui_state": {"existe": False}, "chats_db": {"existe": (d / "chats.db").exists()}, "memory_db": {"existe": (d / "memory.db").exists()}}
    ui = d / "ui_state.json"
    convs: list = []
    if ui.exists():
        r["ui_state"]["existe"] = True
        try:
            data = json.loads(ui.read_text(encoding="utf-8"))
            r["ui_state"]["legible"] = isinstance(data, dict)
            claves = list((data or {}).keys()) if isinstance(data, dict) else []
            r["ui_state"]["claves_conocidas"] = sorted(k for k in claves if CLAVE_CONOCIDA.match(k))
            r["ui_state"]["claves_otras"] = sum(1 for k in claves if not CLAVE_CONOCIDA.match(k))
            c = data.get(CONV_KEY) if isinstance(data, dict) else None
            convs = c if isinstance(c, list) else []
            r["ui_state"]["conversaciones_en_json"] = len(convs)
        except (OSError, ValueError):
            r["ui_state"]["legible"] = False
    if r["chats_db"]["existe"]:
        r["chats_db"]["user_version"] = _user_version(d / "chats.db")
        r["chats_db"]["conversaciones"] = _filas(d / "chats.db", "conversations")
    if r["memory_db"]["existe"]:
        r["memory_db"]["user_version"] = _user_version(d / "memory.db")
        r["memory_db"]["recuerdos"] = _filas(d / "memory.db", "memories")
    r["memory_profile_json"] = (d / "memory_profile.json").exists()
    r["otros_archivos"] = sum(1 for p in d.iterdir() if p.name not in {"ui_state.json", "chats.db", "memory.db", "memory_profile.json"} and not p.name.startswith("chats.db-"))
    r["_huellas_msg"] = sorted(_h(str((m or {}).get("content", ""))) + ":" + str((m or {}).get("role", "")) for c in convs if isinstance(c, dict)
                               for m in (c.get("messages") or []) if isinstance(m, dict))
    r["_n_msg_por_conv"] = [len(c.get("messages") or []) for c in convs if isinstance(c, dict)]
    r["_ids"] = [str(c.get("id")) for c in convs if isinstance(c, dict)]
    return r


# ── Proceso hijo: arranca la app real sobre la copia ─────────────────────────────────────────────────────────────────────
def _hijo(carpeta: str, n: int) -> dict:
    sys.path.insert(0, str(ROOT / "backend"))
    from fastapi.testclient import TestClient
    from app import create_app
    arranques = []
    for i in range(n):
        t0 = time.perf_counter()
        rec: dict = {"n": i + 1}
        try:
            with TestClient(create_app()) as c:
                cs = c.app.state.chat_store
                rec["conversaciones"] = cs.count()
                huellas, por_conv = [], []
                for conv in cs.list_conversations():
                    msgs = (cs.get(conv["id"]) or {}).get("messages", [])
                    por_conv.append(len(msgs))
                    huellas += [_h(str(m.get("content", ""))) + ":" + str(m.get("role", "")) for m in msgs]
                rec["mensajes"] = len(huellas)
                rec["_huellas"] = sorted(huellas)
                rec["_por_conv"] = por_conv
                rec["solo_lectura"] = bool(getattr(c.app.state, "read_only_reason", None))
                rec["causa_solo_lectura"] = str(getattr(c.app.state, "read_only_reason", "") or "")
                ms = c.app.state.memory_store
                rec["memoria_degradada"] = bool(getattr(ms, "degraded", False))
                rec["memoria_error"] = str(getattr(ms, "migration_error", "") or "")
                rec["estado_http"] = c.get("/api/uistate").status_code
                rec["ok_arranque"] = True
        except Exception as exc:  # noqa: BLE001
            rec["ok_arranque"] = False
            rec["error_tipo"] = type(exc).__name__
        rec["segundos"] = round(time.perf_counter() - t0, 2)
        arranques.append(rec)
    return {"arranques": arranques}


def _saneado(texto: str, *rutas: str) -> str:
    for r in rutas:
        texto = texto.replace(r, "<copia>")
    texto = re.sub(r"(/[^\s:'\"]+)+", "<ruta>", texto)
    return texto[:200]


def validar(origen: Path, arranques: int = 3) -> dict:
    origen = Path(origen)
    antes_origen = huella_arbol(origen)
    informe: dict = {"version_informe": 1, "hallazgos": [], "arranques": []}
    with tempfile.TemporaryDirectory(prefix="qa10-perfil-") as tmp:
        tmp = Path(tmp)
        datos = tmp / "datos"
        datos.mkdir()
        informe["archivos_copiados"] = copiar_sin_secretos(origen, datos)
        antes = foto_antes(datos)
        informe["antes"] = {k: v for k, v in antes.items() if not k.startswith("_")}
        informe["antes"]["mensajes_en_json"] = len(antes["_huellas_msg"])
        informe["antes"]["mensajes_por_conversacion"] = {k: sum(1 for n in antes["_n_msg_por_conv"] if _cubeta(n) == k)
                                                          for k in sorted({_cubeta(n) for n in antes["_n_msg_por_conv"]})}
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "USERPROFILE": str(tmp), "ANDROMEDA_DATA_DIR": str(datos),
               "ANDROMEDA_WORKSPACE": str(tmp / "ws"), "PYTHONIOENCODING": "utf-8", "ANDROMEDA_SESSION_TOKEN": "qa10-validacion",
               "ANDROMEDA_OLLAMA_URL": "http://127.0.0.1:9"}           # sin Ollama: no se conecta a nada
        if os.name == "nt":
            env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
        r = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--hijo", str(datos), str(arranques)], capture_output=True,  # nosec B603
                           text=True, env=env, cwd=str(tmp), timeout=900)
        try:
            hijo = json.loads(r.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            informe["hallazgos"].append({"id": "H0", "gravedad": "alta", "texto": "el proceso de arranque no produjo resultado (se cayó antes de terminar)"})
            hijo = {"arranques": []}
        for a in hijo["arranques"]:
            if a.get("causa_solo_lectura"):
                a["causa_solo_lectura"] = _saneado(a["causa_solo_lectura"], str(datos), str(tmp))
            if a.get("memoria_error"):
                a["memoria_error"] = _saneado(a["memoria_error"], str(datos), str(tmp))
        informe["arranques"] = [{k: v for k, v in a.items() if not k.startswith("_")} for a in hijo["arranques"]]
        h = informe["hallazgos"]
        esperadas = antes["_huellas_msg"]
        hay_origen_json = bool(antes["_ids"])
        for a in hijo["arranques"]:
            if not a.get("ok_arranque"):
                h.append({"id": "H1", "gravedad": "alta", "texto": f"arranque {a['n']} falló ({a.get('error_tipo')})"})
                continue
            if a.get("solo_lectura"):
                h.append({"id": "H2", "gravedad": "alta", "texto": f"arranque {a['n']} quedó en solo lectura: {a.get('causa_solo_lectura')}"})
            if a.get("memoria_degradada"):
                h.append({"id": "H3", "gravedad": "alta", "texto": f"arranque {a['n']}: memoria en modo degradado: {a.get('memoria_error')}"})
        ok = [a for a in hijo["arranques"] if a.get("ok_arranque")]
        if ok and hay_origen_json:
            p = ok[0]
            if p["conversaciones"] != len(antes["_ids"]):
                h.append({"id": "H4", "gravedad": "alta", "texto": f"conversaciones: {len(antes['_ids'])} antes, {p['conversaciones']} después"})
            if p["_huellas"] != sorted(esperadas):
                perdidos = len(set(esperadas) - set(p["_huellas"]))
                h.append({"id": "H5", "gravedad": "alta", "texto": f"el contenido de los mensajes no coincide ({len(esperadas)} antes, {len(p['_huellas'])} después, "
                                                                   f"{perdidos} huellas distintas)"})
        if len(ok) > 1 and len({(a['conversaciones'], a['mensajes']) for a in ok}) > 1:
            h.append({"id": "H6", "gravedad": "alta", "texto": "los arranques 2..N cambian los recuentos: la migración no es idempotente"})
        if antes["memory_db"].get("existe"):
            mdb = datos / "memory.db"
            informe["despues"] = {"memory_db": {"user_version": _user_version(mdb), "recuerdos": _filas(mdb, "memories")}}
            if _filas(mdb, "memories") != antes["memory_db"].get("recuerdos"):
                h.append({"id": "H7", "gravedad": "alta", "texto": "el número de recuerdos cambió al migrar"})
        informe.setdefault("despues", {})["chats_db"] = {"user_version": _user_version(datos / "chats.db"), "conversaciones": _filas(datos / "chats.db", "conversations"),
                                                         "mensajes": _filas(datos / "chats.db", "messages")}
        informe["despues"]["copias_previas"] = sorted({re.sub(r"^\d{8}-\d{6}(-\d+)?-?", "", q.name) or "?" for q in (datos / "backups").glob("*")}) if (datos / "backups").exists() else []
        if hay_origen_json and not informe["despues"]["copias_previas"]:
            h.append({"id": "H8", "gravedad": "media", "texto": "no hay copia previa de ui_state.json tras importar"})
    informe["origen_intacto"] = huella_arbol(origen) == antes_origen
    if not informe["origen_intacto"]:
        informe["hallazgos"].append({"id": "H9", "gravedad": "alta", "texto": "¡la carpeta de origen cambió! (no debería: se trabaja sobre una copia)"})
    informe["veredicto"] = "OK" if not [x for x in informe["hallazgos"] if x["gravedad"] == "alta"] else "FALLO"
    return informe


def a_markdown(i: dict) -> str:
    L = ["# Informe QA-10 · validación con perfil 1.1 real (sin datos personales)", "", f"**Veredicto: {i['veredicto']}** · carpeta de origen intacta: {'sí' if i['origen_intacto'] else 'NO'}", ""]
    a = i["antes"]
    L += ["## Antes (copia)", f"- ui_state.json: {a['ui_state']}", f"- chats.db: {a['chats_db']}", f"- memory.db: {a['memory_db']}",
          f"- memory_profile.json: {'sí' if a['memory_profile_json'] else 'no'} · otros archivos: {a['otros_archivos']}",
          f"- mensajes en el JSON: {a.get('mensajes_en_json')} · mensajes por conversación (cubetas): {a.get('mensajes_por_conversacion')}", "", "## Arranques"]
    for x in i["arranques"]:
        L.append(f"- #{x['n']}: ok={x.get('ok_arranque')} conversaciones={x.get('conversaciones')} mensajes={x.get('mensajes')} "
                 f"solo_lectura={x.get('solo_lectura')} memoria_degradada={x.get('memoria_degradada')} {x.get('segundos')} s")
    L += ["", "## Después", f"- {i.get('despues')}", "", "## Hallazgos"]
    L += [f"- [{h['gravedad']}] {h['id']}: {h['texto']}" for h in i["hallazgos"]] or ["- ninguno"]
    L += ["", "_Solo recuentos, versiones y tiempos. No contiene títulos, mensajes, recuerdos ni rutas._", ""]
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    a = sys.argv[1:] if argv is None else argv
    if a and a[0] == "--hijo":
        print(json.dumps(_hijo(a[1], int(a[2]))))
        return 0
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("copia", type=Path, help="COPIA de tu carpeta de datos de la 1.1 (no la original)")
    ap.add_argument("--informe", type=Path, default=Path("informe_qa10"), help="prefijo de salida (.md y .json)")
    ap.add_argument("--arranques", type=int, default=3)
    args = ap.parse_args(a)
    if not args.copia.is_dir():
        print("la carpeta no existe", file=sys.stderr)
        return 2
    inf = validar(args.copia, max(1, args.arranques))
    args.informe.with_suffix(".json").write_text(json.dumps(inf, ensure_ascii=False, indent=1), encoding="utf-8")
    args.informe.with_suffix(".md").write_text(a_markdown(inf), encoding="utf-8")
    print(f"{inf['veredicto']} · informe en {args.informe.with_suffix('.md')}")
    return 0 if inf["veredicto"] == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())
