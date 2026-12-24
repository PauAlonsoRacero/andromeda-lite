#!/usr/bin/env python3
"""check_docs.py — DOC-01/DOC-05: comprobador de enlaces e imágenes y coherencia de versión de los documentos publicados.

    python scripts/check_docs.py             # enlaces/imágenes locales + coherencia de versión (sin red)
    python scripts/check_docs.py --online    # además comprueba con HEAD los enlaces https (el CI lo usa con límite de tiempo; falla solo si responde 404/410)

Documentos publicados (los que lee quien llega al repositorio): README*.md, SECURITY.md, CONTRIBUTING.md, docs/guia, docs/plugins, docs/arquitectura,
docs/releases y docs/desplegar-docker.md. Los documentos internos antiguos de docs/ no se revisan aquí.

Coherencia de versión (fuente única: VERSION, propagada por scripts/sync_version.py):
  · las insignias estáticas de versión de README*.md coinciden con VERSION (o no hay: se prefiere la insignia dinámica de GitHub);
  · el marcador <!-- version:series -->…<!-- /version --> de README*.md y SECURITY.md es la serie de VERSION (X.Y.x);
  · cada docs/releases/v<X.Y.Z>*.md abre con un título que nombra esa misma versión;
  · existen las notas de la versión actual, o el CHANGELOG lo dice explícitamente (no hay etiqueta sin notas).
"""
from __future__ import annotations

import argparse
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PUBLICOS = ["README.md", "README.es.md", "SECURITY.md", "CONTRIBUTING.md", "docs/guia", "docs/plugins", "docs/arquitectura", "docs/releases", "docs/desplegar-docker.md"]
_MD_LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\)")
_HTML_ATTR = re.compile(r"""(?:src|href|srcset)\s*=\s*["']([^"']+)["']""", re.I)
_FENCE = re.compile(r"^(```|~~~).*?^\1", re.S | re.M)
_SERIES = re.compile(r"<!--\s*version:series\s*-->(.*?)<!--\s*/version\s*-->", re.S)


def slug(h: str) -> str:
    """Ancla de un encabezado al estilo GitHub."""
    h = re.sub(r"`|\*|_|\[|\]|\(.*?\)", "", h.strip().lower())
    h = re.sub(r"[^\w\- ]", "", h, flags=re.U)
    return h.replace(" ", "-")


def anclas(texto: str) -> set[str]:
    texto = _FENCE.sub("", texto)
    out, cuenta = set(), {}
    for m in re.finditer(r"^#{1,6}\s+(.+?)\s*#*\s*$", texto, re.M):
        s = slug(m.group(1))
        n = cuenta.get(s, 0)
        cuenta[s] = n + 1
        out.add(s if n == 0 else f"{s}-{n}")
    out |= {m.group(1) for m in re.finditer(r'<a\s+(?:name|id)="([^"]+)"', texto)}
    return out


def archivos_publicados(raiz: Path = RAIZ) -> list[Path]:
    out: list[Path] = []
    for p in PUBLICOS:
        f = raiz / p
        if f.is_file():
            out.append(f)
        elif f.is_dir():
            out += sorted(x for x in f.rglob("*.md"))
    return out


def enlaces(texto: str) -> list[str]:
    sin_codigo = _FENCE.sub("", texto)
    sin_codigo = re.sub(r"`[^`\n]*`", "", sin_codigo)
    urls = [m.group(1) for m in _MD_LINK.finditer(sin_codigo)] + [m.group(1) for m in _HTML_ATTR.finditer(sin_codigo)]
    out = []
    for u in urls:
        out += [x.split()[0] for x in u.split(",") if x.strip()] if "," in u and " " in u.strip() else [u]    # srcset con varias entradas
    return out


def comprobar_enlaces(raiz: Path = RAIZ, archivos: list[Path] | None = None, online: bool = False) -> list[str]:
    problemas: list[str] = []
    cache: dict[Path, set[str]] = {}
    for f in archivos if archivos is not None else archivos_publicados(raiz):
        texto = f.read_text(encoding="utf-8")
        for u in enlaces(texto):
            u = u.strip()
            rel = f.relative_to(raiz).as_posix() if raiz in f.parents else f.name
            if not u or u.startswith(("mailto:", "tel:", "data:")):
                continue
            if re.match(r"^https?://", u, re.I):
                if online and (err := _head(u)):
                    problemas.append(f"{rel}: {u} → {err}")
                continue
            ruta, _, ancla = u.partition("#")
            ruta = ruta.split("?")[0]
            destino = f if not ruta else (raiz / ruta.lstrip("/") if ruta.startswith("/") else (f.parent / ruta)).resolve()
            if not destino.exists():
                problemas.append(f"{rel}: «{u}» no existe")
                continue
            if ancla and destino.is_file() and destino.suffix.lower() == ".md":
                a = cache.setdefault(destino, anclas(destino.read_text(encoding="utf-8")))
                if ancla.lower() not in a:
                    problemas.append(f"{rel}: la ancla «#{ancla}» no existe en {destino.name}")
    return problemas


def _head(url: str) -> str | None:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "andromeda-doc-check"})
    try:
        urllib.request.urlopen(req, timeout=8)  # nosec B310 — esquema http(s) comprobado arriba
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}" if e.code in (404, 410) else None          # 403/429/405 de los CDN no son enlaces rotos
    except Exception:                                                      # noqa: BLE001 — sin red no se acusa al documento
        return None
    return None


def serie(version: str) -> str:
    m = re.match(r"^(\d+)\.(\d+)", version.strip())
    return f"{m.group(1)}.{m.group(2)}.x" if m else version


def coherencia_version(raiz: Path = RAIZ) -> list[str]:
    problemas: list[str] = []
    version = (raiz / "VERSION").read_text(encoding="utf-8").strip()
    esperada = serie(version)
    for nombre in ("README.md", "README.es.md", "SECURITY.md"):
        f = raiz / nombre
        if not f.exists():
            continue
        t = f.read_text(encoding="utf-8")
        for m in re.finditer(r"img\.shields\.io/badge/version-([0-9][^-\"')\s]*)-", t):
            if m.group(1) != version:
                problemas.append(f"{nombre}: la insignia fija de versión dice {m.group(1)} y VERSION es {version}")
        marcas = _SERIES.findall(t)
        if nombre != "README.es.md" or marcas:
            if nombre == "SECURITY.md" and not marcas:
                problemas.append("SECURITY.md: falta el marcador <!-- version:series -->…<!-- /version --> de la serie soportada")
        for x in marcas:
            if x.strip() != esperada:
                problemas.append(f"{nombre}: la serie soportada dice «{x.strip()}» y VERSION pide «{esperada}» (ejecuta scripts/sync_version.py)")
    notas = raiz / "docs" / "releases"
    if notas.is_dir():
        for f in sorted(notas.glob("v*.md")):
            m = re.match(r"^v(\d+\.\d+\.\d+)", f.name)
            if not m:
                continue
            titulo = next((ln for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()), "")
            if m.group(1) not in titulo:
                problemas.append(f"docs/releases/{f.name}: el título «{titulo[:60]}» no nombra la versión {m.group(1)}")
        if not list(notas.glob(f"v{version}*.md")):
            cl = (raiz / "CHANGELOG.md").read_text(encoding="utf-8") if (raiz / "CHANGELOG.md").exists() else ""
            if f"notas de {version}" not in cl.lower() and f"notas {version}" not in cl.lower():
                problemas.append(f"docs/releases: no hay notas de la versión actual ({version}) y el CHANGELOG no dice que estén pendientes")
    return problemas


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--online", action="store_true")
    a = p.parse_args(argv)
    problemas = comprobar_enlaces(online=a.online) + coherencia_version()
    for x in problemas:
        print("✗ " + x)
    print("documentos: " + ("coherentes" if not problemas else f"{len(problemas)} problema(s)"))
    return 1 if problemas else 0


if __name__ == "__main__":
    sys.exit(main())
