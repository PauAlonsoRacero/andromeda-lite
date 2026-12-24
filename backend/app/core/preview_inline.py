"""core/preview_inline.py — una página creada por el agente se ve con SU CSS, sus imágenes y (si se permiten) sus scripts.

La vista previa va en un iframe aislado (origen opaco), y el navegador bloquea lo que ese iframe pide al servidor
(`Cross-Origin-Resource-Policy: same-origin`): la página salía sin estilos. Abrir esa cabecera dejaría que otras webs incrustaran archivos
del usuario, así que se incrustan aquí los recursos RELATIVOS, con las mismas comprobaciones de ruta que el propio archivo y con tope."""
from __future__ import annotations

import base64
import html
import re
from collections.abc import Callable
from pathlib import Path
from urllib.parse import unquote, urlsplit

from app.platform_support import text_encoding as _te

MAX_PAGE = 4_000_000
MAX_ASSET = 4_000_000
MAX_TOTAL = 16_000_000
_MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml",
          ".ico": "image/x-icon", ".avif": "image/avif", ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf", ".otf": "font/otf"}
_LINK = re.compile(r"<link\b[^>]*>", re.I)
_SCRIPT = re.compile(r"<script\b([^>]*)>\s*</script\s*>", re.I)
_IMG = re.compile(r"(<(?:img|source|image)\b[^>]*?\s(?:src|href)\s*=\s*)(\"[^\"]*\"|'[^']*'|[^\s>\"']+)", re.I)
_URL = re.compile(r"url\(\s*(\"[^\"]*\"|'[^']*'|[^)\"'\s]+)\s*\)", re.I)


def _attr(tag: str, name: str) -> str | None:
    m = re.search(rf"\s{name}\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>\"']+)", tag, re.I)
    return html.unescape(m.group(1).strip("\"'")) if m else None


class _Assets:
    def __init__(self, resolve: Callable[[str], Path]) -> None:
        self.resolve, self.left = resolve, MAX_TOTAL

    def path(self, base: str, ref: str) -> str | None:
        """Ruta dentro de la carpeta, o None si es de fuera (URL, absoluta, ancla o se sale con ..)."""
        u = urlsplit(ref.strip())
        if u.scheme or u.netloc or not u.path or u.path.startswith(("/", "\\")):
            return None
        out: list[str] = base.split("/")[:-1]
        for p in unquote(u.path).split("/"):
            if p == "..":
                if not out:
                    return None
                out.pop()
            elif p not in ("", "."):
                out.append(p)
        return "/".join(out)

    def read(self, rel: str | None, exts) -> tuple[Path, bytes] | None:
        if rel is None:
            return None
        try:
            p = self.resolve(rel)
            if p.suffix.lower() not in exts or not p.is_file() or p.stat().st_size > min(MAX_ASSET, self.left):
                return None
            b = p.read_bytes()
        except Exception:                                   # noqa: BLE001 — fuera de la carpeta, sensible o ilegible: se queda como estaba
            return None
        self.left -= len(b)
        return p, b

    def data(self, base: str, ref: str) -> str | None:
        r = self.read(self.path(base, ref), _MEDIA)
        return f"data:{_MEDIA[r[0].suffix.lower()]};base64,{base64.b64encode(r[1]).decode()}" if r else None

    def css(self, rel: str, raw: bytes) -> str:
        def url(m: re.Match) -> str:
            d = self.data(rel, m.group(1).strip("\"'"))
            return f'url("{d}")' if d else m.group(0)
        return _URL.sub(url, _te.decode_lossy(raw)).replace("</", "<\\/")


def inline_page(rel: str, page: Path, resolve: Callable[[str], Path], scripts: bool = False) -> str | None:
    """HTML con sus recursos relativos dentro; None si no hay nada que incrustar (se sirve el archivo tal cual)."""
    if page.suffix.lower() not in (".html", ".htm") or page.stat().st_size > MAX_PAGE:
        return None
    src = _te.decode_lossy(page.read_bytes())
    a, tail = _Assets(resolve), []

    def link(m: re.Match) -> str:
        tag = m.group(0)
        if "stylesheet" not in (_attr(tag, "rel") or "").lower():
            return tag
        ref = a.path(rel, _attr(tag, "href") or "")
        r = a.read(ref, (".css",))
        media = _attr(tag, "media")
        if r is None:
            return tag
        abre = f'<style media="{html.escape(media)}">' if media else "<style>"
        return abre + a.css(ref or "", r[1]) + "</style>"

    def img(m: re.Match) -> str:
        d = a.data(rel, html.unescape(m.group(2).strip("\"'")))
        return f'{m.group(1)}"{d}"' if d else m.group(0)

    def script(m: re.Match) -> str:
        r = a.read(a.path(rel, _attr("<s" + m.group(1), "src") or ""), (".js", ".mjs"))
        if r is None:
            return m.group(0)
        modulo = (_attr("<s" + m.group(1), "type") or "").lower() == "module"
        cuerpo = re.sub("</(script)", r"<\\/\1", _te.decode_lossy(r[1]), flags=re.I)
        code = ("<script type=module>" if modulo else "<script>") + cuerpo + "</script>"
        if modulo or not re.search(r"\sdefer\b", m.group(1), re.I):
            return code
        tail.append(code)                                   # `defer` no vale en un script incrustado: va al final
        return ""

    out = _IMG.sub(img, _LINK.sub(link, src))
    if scripts:
        out = _SCRIPT.sub(script, out)
        if tail:
            i = out.lower().rfind("</body")
            out = out + "".join(tail) if i < 0 else out[:i] + "".join(tail) + out[i:]
    return None if out == src else out
