"""scripts/real/bundle.py — empaqueta los resultados en andromeda-real-<fecha>.zip, anonimizados y verificados, para poder enviarlos.

    python -m scripts.real.bundle DIR [--zip RUTA] [--strict] [--max-mb 40]

- Solo entra lo que está DENTRO de DIR (los enlaces simbólicos que apuntan fuera y las rutas con «..» se descartan).
- Texto (.json .jsonl .md .txt .log .csv .html ...): se reescribe anonimizado: rutas de usuario (/Users/x, /home/x, C:\\Users\\x) → <user>, nombre de equipo →
  <host>, correos → <email>, y secretos por patrón (claves sk-…, ghp_…, AKIA…, JWT, Bearer, cabeceras de token, claves privadas…) → <REDACTED:tipo>.
- Binarios (png, webm, zip de trazas…): se escanean por bytes (los zip, miembro a miembro); si contienen un secreto se EXCLUYEN y se anota.
- Nunca se incluyen bases de datos (.db/.sqlite/.duckdb), .env, claves (.pem/.key), id_rsa*, ficheros llamados secrets*/credentials*.
- Tras escribir el zip se vuelve a leer y se re-escanea: si queda algún secreto se BORRA el zip y se sale con código 3.
- --strict: aborta (código 3, sin zip) si se detecta cualquier secreto en el original, en lugar de redactarlo.
Incluye MANIFEST.json (ficheros, tamaños, sha256, redacciones, excluidos) y LEEME-BUNDLE.txt.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import io
import json
import os
import platform
import re
import socket
import sys
import zipfile
from datetime import datetime
from pathlib import Path

TEXT_EXT = {".json", ".jsonl", ".md", ".txt", ".log", ".csv", ".html", ".htm", ".yaml", ".yml", ".xml", ".ndjson", ".tsv", ".js", ".py", ".har", ".svg"}
BIN_EXT = {".png", ".jpg", ".jpeg", ".webm", ".mp4", ".zip", ".gif", ".webp", ".pdf"}
NEVER_EXT = {".db", ".sqlite", ".sqlite3", ".duckdb", ".pem", ".key", ".p12", ".pfx", ".keystore", ".env", ".gguf", ".bin", ".safetensors"}
NEVER_NAME = re.compile(r"(^\.env|^id_(rsa|ed25519|ecdsa)|secrets?|credentials?|\.netrc|keychain|^token)", re.I)

SECRETOS: list[tuple[str, re.Pattern]] = [
    ("anthropic", re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}")),
    ("openai", re.compile(r"sk-(?:proj-)?[A-Za-z0-9_\-]{20,}")),
    ("github", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}")),
    ("huggingface", re.compile(r"\bhf_[A-Za-z0-9]{30,}")),
    ("aws", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("google", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("slack", re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{10,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("clave_privada", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----[\s\S]*?(?:-----END (?:[A-Z]+ )?PRIVATE KEY-----|$)")),
    ("bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=\-]{16,}")),
    ("cabecera_token", re.compile(r"(?i)(x-andromeda-token|x-api-key|authorization)['\"]?\s*[:=]\s*['\"]?[A-Za-z0-9._~+/=\-]{12,}")),
    ("asignacion_secreta", re.compile(r"(?i)\b(?:api[_\-]?key|secret|token|passw(?:or)?d|passwd|client_secret)['\"]?\s*[:=]\s*['\"]?[A-Za-z0-9_\-+/=.]{16,}")),
    ("meta_token_andromeda", re.compile(r'(?i)name="andromeda-(?:session-)?token"\s+content="[^"]{8,}"')),
]
EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
RUTA_USUARIO = [re.compile(r"/Users/[^/\s\"'\\:]+"), re.compile(r"/home/[^/\s\"'\\:]+"), re.compile(r"(?i)[A-Z]:\\{1,2}Users\\{1,2}[^\\\s\"':]+")]


def _nombres_locales() -> tuple[list[str], list[str]]:
    hosts = {h for h in (socket.gethostname(), platform.node()) if h and h.lower() not in ("localhost", "")}
    hosts |= {h.split(".")[0] for h in list(hosts) if len(h.split(".")[0]) >= 4}
    users = set()
    try:
        users.add(getpass.getuser())
    except Exception:                                  # noqa: BLE001
        pass
    return sorted(hosts, key=len, reverse=True), sorted((u for u in users if len(u) >= 3 and u.lower() not in ("root", "user", "admin")), key=len, reverse=True)


def detectar(texto: str) -> list[tuple[str, int]]:
    """[(tipo, nº)] de secretos por patrón en el texto (sin tocar)."""
    out = []
    for tipo, rx in SECRETOS:
        n = len(rx.findall(texto))
        if n:
            out.append((tipo, n))
    return out


def anonimizar(texto: str, hosts=None, users=None) -> tuple[str, dict]:
    """Devuelve (texto anonimizado, recuento por categoría)."""
    cuenta: dict[str, int] = {}
    if hosts is None or users is None:
        hosts, users = _nombres_locales()
    for tipo, rx in SECRETOS:
        texto, n = rx.subn(f"<REDACTED:{tipo}>", texto)
        if n:
            cuenta[tipo] = cuenta.get(tipo, 0) + n
    home = os.path.expanduser("~")
    if home and len(home) > 3:
        texto, n = re.subn(re.escape(home) + r"(?=[/\\\"' \n]|$)", "<home>", texto)
        if n:
            cuenta["ruta_home"] = n
    for rx in RUTA_USUARIO:
        texto, n = rx.subn(lambda m: re.sub(r"[^/\\:]+$", "<user>", m.group(0)), texto)
        if n:
            cuenta["ruta_usuario"] = cuenta.get("ruta_usuario", 0) + n
    texto, n = EMAIL.subn("<email>", texto)
    if n:
        cuenta["email"] = n
    for h in hosts:
        texto, n = re.subn(r"(?i)(?<![A-Za-z0-9_\-])" + re.escape(h) + r"(?![A-Za-z0-9_\-])", "<host>", texto)
        if n:
            cuenta["host"] = cuenta.get("host", 0) + n
    for u in users:
        texto, n = re.subn(r"(?<![A-Za-z0-9_\-])" + re.escape(u) + r"(?![A-Za-z0-9_\-])", "<user>", texto)
        if n:
            cuenta["usuario"] = cuenta.get("usuario", 0) + n
    return texto, cuenta


def _secretos_en_bytes(b: bytes) -> list[tuple[str, int]]:
    return detectar(b.decode("latin-1", "ignore"))


def _zip_tiene_secretos(data: bytes) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for i in z.infolist():
                if i.file_size > 8 * 2**20 or i.is_dir():
                    continue
                out += _secretos_en_bytes(z.read(i))
    except (zipfile.BadZipFile, OSError, RuntimeError):
        out += _secretos_en_bytes(data)
    return out


def recopilar(d: Path, max_bytes: int):
    """(incluir[Path rel], excluidos[{ruta, motivo}]) — nada fuera de d."""
    root = d.resolve()
    inc, exc = [], []
    for dp, dn, fn in os.walk(root, followlinks=False):
        for f in sorted(fn):
            p = Path(dp) / f
            rel = p.relative_to(root)
            motivo = None
            if p.is_symlink():
                try:
                    p.resolve().relative_to(root)
                except ValueError:
                    motivo = "enlace simbólico que apunta fuera de la carpeta"
            if motivo is None:
                if p.suffix.lower() in NEVER_EXT or NEVER_NAME.search(p.name):
                    motivo = "tipo de fichero que nunca se incluye (BD, claves, .env, modelos)"
                elif f.startswith("andromeda-real-") and p.suffix == ".zip":
                    motivo = "bundle anterior"
                elif p.stat().st_size > max_bytes:
                    motivo = f"pesa más de {max_bytes // 2**20} MB"
                elif p.suffix.lower() not in TEXT_EXT | BIN_EXT:
                    motivo = "extensión no reconocida"
            if motivo:
                exc.append({"ruta": str(rel), "motivo": motivo})
            else:
                inc.append(rel)
    return inc, exc


def empaquetar(d: Path, zip_path: Path | None = None, strict: bool = False, max_mb: int = 40) -> dict:
    d = Path(d).resolve()
    if not d.is_dir():
        return {"ok": False, "error": f"no existe {d}", "codigo": 2}
    inc, excluidos = recopilar(d, max_mb * 2**20)
    hosts, users = _nombres_locales()
    ficheros, contenidos, total_redac = [], {}, {}
    for rel in inc:
        p = d / rel
        raw = p.read_bytes()
        if p.suffix.lower() in TEXT_EXT:
            txt = raw.decode("utf-8", "replace")
            if strict and detectar(txt):
                return {"ok": False, "codigo": 3, "error": f"--strict: secreto detectado en {rel}: {detectar(txt)}", "excluidos": excluidos}
            nuevo, cnt = anonimizar(txt, hosts, users)
            data = nuevo.encode("utf-8")
            for k, v in cnt.items():
                total_redac[k] = total_redac.get(k, 0) + v
            contenidos[str(rel)] = data
            ficheros.append({"ruta": str(rel).replace("\\", "/"), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()[:16], "redacciones": cnt})
        else:
            sec = _zip_tiene_secretos(raw) if p.suffix.lower() == ".zip" else _secretos_en_bytes(raw) if len(raw) < 8 * 2**20 else []
            if sec:
                if strict:
                    return {"ok": False, "codigo": 3, "error": f"--strict: secreto detectado en binario {rel}: {sec}", "excluidos": excluidos}
                excluidos.append({"ruta": str(rel), "motivo": f"binario con posibles secretos {sec}: excluido"})
                continue
            contenidos[str(rel)] = raw
            ficheros.append({"ruta": str(rel).replace("\\", "/"), "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()[:16], "redacciones": {}})
    fecha = datetime.now().strftime("%Y%m%d-%H%M")
    zp = Path(zip_path) if zip_path else d.parent / f"andromeda-real-{fecha}.zip"
    manifest = {"generado": datetime.now().isoformat(timespec="seconds"), "origen": d.name, "ficheros": ficheros, "excluidos": excluidos, "redacciones_totales": total_redac,
                "anonimizacion": "rutas de usuario→<user>/<home>, equipo→<host>, correos→<email>, secretos por patrón→<REDACTED:tipo>"}
    leeme = ("Resultados del kit de pruebas reales de Andromeda Lite 1.2 beta (anonimizados).\n"
             "Entra: informes, resúmenes y casos (.json/.jsonl/.md), logs de los módulos, capturas y trazas de la UI.\n"
             "No entra: bases de datos, claves, .env, modelos, nada fuera de la carpeta de resultados.\n"
             f"Redacciones: {json.dumps(total_redac, ensure_ascii=False)}\nExcluidos: {len(excluidos)} (ver MANIFEST.json).\n")
    zp.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, data in contenidos.items():
            z.writestr(str(Path("resultados") / rel).replace("\\", "/"), data)
        z.writestr("MANIFEST.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        z.writestr("LEEME-BUNDLE.txt", leeme)
    # Verificación final: se relee el zip y no debe quedar ningún secreto ni la ruta del usuario.
    quedan = []
    home = os.path.expanduser("~")
    with zipfile.ZipFile(zp) as z:
        for i in z.infolist():
            b = z.read(i)
            if i.filename.endswith(".zip"):
                s = _zip_tiene_secretos(b)
            elif Path(i.filename).suffix.lower() in TEXT_EXT or i.filename.endswith(".json") or i.filename.endswith(".txt"):
                t = b.decode("utf-8", "replace")
                s = detectar(t)
                if len(home) > 5 and home in t:
                    s.append(("ruta_home", 1))
            else:
                s = _secretos_en_bytes(b)
            if s:
                quedan.append((i.filename, s))
    if quedan:
        zp.unlink(missing_ok=True)
        return {"ok": False, "codigo": 3, "error": f"verificación fallida: quedan secretos tras anonimizar: {quedan[:3]}", "excluidos": excluidos}
    return {"ok": True, "codigo": 0, "zip": str(zp), "ficheros": len(ficheros), "excluidos": excluidos, "redacciones": total_redac,
            "bytes": zp.stat().st_size, "verificado_sin_secretos": True}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bundle", description=__doc__.splitlines()[0])
    ap.add_argument("dir")
    ap.add_argument("--zip")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--max-mb", type=int, default=40)
    a = ap.parse_args(argv)
    r = empaquetar(Path(a.dir), Path(a.zip) if a.zip else None, a.strict, a.max_mb)
    if not r["ok"]:
        print(f"[bundle] ABORTADO: {r['error']}", file=sys.stderr)
        return r.get("codigo", 3)
    print(f"[bundle] {r['zip']} · {r['ficheros']} ficheros · {r['bytes'] // 1024} KB · redacciones {r['redacciones'] or 'ninguna'} · "
          f"excluidos {len(r['excluidos'])} · verificado sin secretos")
    print("[bundle] revisa MANIFEST.json dentro del zip antes de enviarlo.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
