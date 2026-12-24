"""lint.py — revisión automática de lo que el agente acaba de escribir. Devuelve avisos concretos que se añaden al resultado de write_file
para que el modelo los corrija en el mismo turno (los modelos pequeños no revisan su trabajo si nadie se lo pide)."""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

from app.platform_support.language import detect_lang

_VOID = {"meta", "link", "img", "br", "hr", "input", "source", "area", "base", "col", "embed", "param", "track", "wbr"}
_SKIP_SRC = re.compile(r"^(https?:|//|data:|#|mailto:|tel:|javascript:)", re.I)


def web_language(prompt: str, fallback: str) -> str:
    """Idioma del contenido solicitado, independiente de la interfaz de escritorio."""
    languages = {"inglés": "en", "english": "en", "español": "es", "spanish": "es",
                 "catalán": "ca", "francés": "fr", "alemán": "de", "chino": "zh"}
    explicit = re.search(r"\b(?:en|in) (inglés|english|español|spanish|catalán|francés|alemán|chino)\b", prompt, re.I)
    if explicit:
        return languages[explicit[1].lower()]
    if detect_lang(prompt) == "es":
        return "es"
    if re.search(r"\b(?:build|create|design) (?:a|an|the)\b", prompt, re.I):
        return "en"
    return fallback


class _Scan(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.empty_links: list[int] = []
        self.ids: set[str] = set()
        self.anchors: set[str] = set()
        self.tags: set[str] = set()
        self.local: list[str] = []
        self.inline_style = 0
        self.lang = ""
        self.viewport = False
        self.title = ""
        self._in_title = False
        self.errors: list[str] = []
        self.imgs_sin_alt = 0
        self.text = 0
        self.scripts: list[tuple[int, str]] = []        # (línea de inicio, código) de cada <script> en línea
        self._in_script: list | None = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.add(tag)
        if tag == "a" and a.get("href") == "#":
            self.empty_links.append(self.getpos()[0])
        if a.get("id"):
            self.ids.add(a["id"])
        if tag == "a" and (a.get("href") or "").startswith("#"):
            self.anchors.add(a["href"][1:])
        if tag == "script" and not a.get("src") and (a.get("type") or "text/javascript").lower() in (
                "text/javascript", "module", "application/javascript", ""):
            self._in_script = [self.getpos()[0], []]
        if tag == "html":
            self.lang = (a.get("lang") or "").lower()
        if tag == "meta" and (a.get("name") or "").lower() == "viewport":
            self.viewport = True
        if tag == "title":
            self._in_title = True
        for k in ("src", "href"):
            v = a.get(k)
            if v and not _SKIP_SRC.match(v) and tag in ("img", "script", "link", "source", "video", "audio"):
                self.local.append(v.split("?")[0].split("#")[0])
        if tag == "img" and not a.get("alt"):
            self.imgs_sin_alt += 1
        if tag not in _VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag == "script" and self._in_script is not None:
            self.scripts.append((self._in_script[0], "".join(self._in_script[1])))
            self._in_script = None
        if tag == "title":
            self._in_title = False
        if tag in _VOID:
            return
        if tag in self.stack:
            while self.stack and self.stack[-1] != tag:
                self.errors.append(f"<{self.stack.pop()}> sin cerrar")
            self.stack.pop()
        else:
            self.errors.append(f"</{tag}> sobra")

    def handle_data(self, data):
        if self._in_script is not None:
            self._in_script[1].append(data)
            return
        if self._in_title:
            self.title += data
        self.text += len(data.strip())


def lint_html(src: str, base_dir: Path | None, ui_lang: str = "es") -> list[str]:
    p = _Scan()
    try:
        p.feed(src)
        p.close()
    except Exception as exc:                                         # noqa: BLE001
        return [f"el HTML no se puede analizar: {type(exc).__name__}"]
    w: list[str] = []
    if "html" not in p.tags or "body" not in p.tags:
        w.append("faltan <html> o <body>")
    if not src.lstrip().lower().startswith("<!doctype"):
        w.append("falta <!DOCTYPE html>")
    if not p.viewport:
        w.append('falta <meta name="viewport" content="width=device-width, initial-scale=1"> (sin él no es responsive en móvil)')
    if not p.title.strip():
        w.append("falta <title>")
    if p.lang and ui_lang and p.lang[:2] != ui_lang[:2]:
        w.append(f'<html lang="{p.lang}"> no coincide con el idioma del usuario ({ui_lang}): cámbialo y escribe el contenido en ese idioma')
    for e in dict.fromkeys(p.errors[:6]):
        w.append(f"estructura: {e}")
    for s in p.stack[:4]:
        w.append(f"estructura: <{s}> sin cerrar")
    if base_dir is not None:
        for ref in dict.fromkeys(p.local):
            try:
                if not (base_dir / ref).exists():
                    w.append(f"referencia a un archivo que NO existe: «{ref}» (la imagen/recurso saldrá roto): usa SVG inline, emojis o degradados CSS, o una URL real")
            except OSError:
                pass
    if p.imgs_sin_alt:
        w.append(f"{p.imgs_sin_alt} imagen(es) sin atributo alt")
    if not ({"header", "main", "footer"} & p.tags):
        w.append("usa etiquetas semánticas (<header>, <main>, <footer>)")
    if "@media" not in src:
        w.append("no hay ningún @media: añade reglas para pantallas pequeñas")
    if ":root" not in src and "--" not in src:
        w.append("no usa variables CSS (:root { --color: … }): define una paleta coherente")
    if re.search(r"\bProduct(?:o)? ?\d\b|\bLorem ipsum\b|\b(?-i:TODO)\s*:", src, re.I):
        w.append("hay contenido de relleno («Producto 1», lorem ipsum, TODO): escribe contenido real")
    if "<script" not in src.lower() and re.search(r"(carrito|cart|add to cart|añadir)", src, re.I):
        w.append("hay botones de carrito/añadir pero ningún <script>: no harán nada; implementa la lógica")
    if len(src) < 2500:
        w.append(f"el archivo es muy corto ({len(src)} caracteres) para lo que se pidió: desarróllalo")
    if "" in p.anchors:
        lines = ", ".join(map(str, p.empty_links[:8]))
        w.append(f'Líneas {lines}: href="#" sin destino. Usa href="#inicio" con id="inicio" en la cabecera, o un botón con acción.')
    for target in sorted(p.anchors - p.ids - {""})[:3]:
        w.append(f"enlace sin destino #{target[:80]}: revisa el id de la sección")
    if re.search(r"<nav\b[^>]*>[^<]*<button\b", src, re.I):
        css = "\n".join(re.findall(r"<style\b[^>]*>(.*?)</style>", src, re.I | re.S))
        if re.search(r"(?:^|})\s*nav\s*\{[^}]*display\s*:\s*none\b", css, re.I):
            w.append("El menú con botones empieza oculto. Comprueba que se pueda abrir o usa display:flex y flex-wrap:wrap.")
        if re.search(r"\bheader\s*\{[^}]*position\s*:\s*fixed", css, re.I) and not re.search(
            r"\bnav\s*\{[^}]*flex-wrap\s*:\s*wrap", css, re.I
        ):
            w.append("Comprueba los botones a 360px. Usa header en flujo normal y nav con flex-wrap:wrap para evitar recortes.")
    for linea0, code in p.scripts:
        if re.search(r"\bautor\s*:", code) and not re.search(r"\bauthor\s*:", code) and ".author}" in code:
            w.append("Comprueba .author en la plantilla. Los datos usan autor y puede mostrarse undefined.")
        # Un receptor de método escrito de dos maneras dentro del mismo bucle.
        for var, body in re.findall(r"\.forEach\(\s*\(?([a-zA-Z_$][\w$]*)\)?\s*=>\s*\{(.{0,1200}?)\}\s*\)", code, re.S):
            for name in set(re.findall(r"(?<![.\w$])([a-zA-Z_$][\w$]*)\.(?:setAttribute|removeAttribute)\(", body)):
                if len(var) >= 5 and name != var and name[:3] == var[:3] and code.count(name) == 1:
                    w.append(f"Revisa {name} en el bucle de {var}. Un nombre incorrecto detiene el filtro.")
        targets = set(re.findall(r"""getElementById\(\s*['"]([\w:-]+)['"]\s*\)""", code))
        for target in sorted(targets - p.ids)[:3]:
            w.append(f"JavaScript línea {linea0}: no existe id={target[:80]} en el HTML inicial. Comprueba el selector antes de usarlo.")
        if "" in p.anchors and "querySelector(this.getAttribute(" in code:
            w.append("querySelector('#') falla. Comprueba el fragmento y usa getElementById.")
        for e in js_problemas(code)[:2]:
            w.append(f"JavaScript del <script> de la línea {linea0}: {e} (el script no se ejecutará: ningún botón funcionará)")
    return w


def lint_file(path: Path, content: str, ui_lang: str = "es") -> list[str]:
    ext = path.suffix.lower()
    if ext in (".html", ".htm"):
        return lint_html(content, path.parent, ui_lang)
    if ext in (".js", ".mjs", ".cjs"):
        return [f"JavaScript: {e}" for e in js_problemas(content)[:3]]
    if ext == ".json":
        try:
            json.loads(content)
        except ValueError as exc:
            return [f"JSON inválido: {exc}"]
    if ext == ".py":
        try:
            compile(content, str(path), "exec")
        except SyntaxError as exc:
            return [f"error de sintaxis en la línea {exc.lineno}: {exc.msg}"]
    return []


# ── JavaScript: errores de sintaxis que rompen el script entero ─────────────────────────────────────────────────────────────
# Registro de Pau (06/11/2026): gemma3:27b escribió `${item.name} - $${item.price}";` (abre con ` y cierra con "): una cadena sin
# cerrar que tumba TODO el <script> y deja muertos los botones. El linter de HTML no miraba el JS. Primero se usa `node --check`
# si está instalado; si no, un analizador propio de cadenas, plantillas, comentarios y paréntesis (no es un parser completo:
# solo busca lo que impide ejecutar el script).
_REGEX_PREV = set("(,=:[!&|?{};+-*%<>~^") | {""}


def _js_scan(code: str) -> list[str]:
    errs: list[str] = []
    pila: list[tuple[str, int]] = []                      # ( [ { y ${ abiertos, con su línea
    i, n, linea = 0, len(code), 1
    prev = ""                                             # último carácter significativo (para distinguir / de división y de regex)
    cierre = {")": "(", "]": "[", "}": "{"}

    def leer_cadena(q: str, i: int, linea: int):
        ini = linea
        i += 1
        while i < n:
            c = code[i]
            if c == "\\":
                if i + 1 < n and code[i + 1] == "\n":
                    linea += 1
                i += 2
                continue
            if c == "\n":
                if q != "`":
                    return i, linea, f"cadena {q}…{q} sin cerrar en la línea {ini}"
                linea += 1
            if c == q:
                return i + 1, linea, None
            if q == "`" and c == "$" and i + 1 < n and code[i + 1] == "{":
                return i + 2, linea, "${"                 # el cuerpo de ${…} se analiza como código
            i += 1
        return i, linea, f"cadena {q}…{q} sin cerrar desde la línea {ini}"

    while i < n:
        c = code[i]
        if c == "\n":
            linea += 1
            i += 1
            continue
        if c in " \t\r":
            i += 1
            continue
        if c == "/" and i + 1 < n and code[i + 1] == "/":
            j = code.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "/" and i + 1 < n and code[i + 1] == "*":
            j = code.find("*/", i + 2)
            if j < 0:
                errs.append(f"comentario /* sin cerrar desde la línea {linea}")
                break
            linea += code.count("\n", i, j)
            i = j + 2
            continue
        if c == "/" and prev in _REGEX_PREV:              # literal de expresión regular: se salta
            j, en_clase = i + 1, False
            while j < n and code[j] != "\n":
                if code[j] == "\\":
                    j += 2
                    continue
                if code[j] == "[":
                    en_clase = True
                elif code[j] == "]":
                    en_clase = False
                elif code[j] == "/" and not en_clase:
                    break
                j += 1
            i, prev = j + 1, "x"
            continue
        if c in "'\"`":
            i, linea, e = leer_cadena(c, i, linea)
            if e == "${":
                pila.append(("${", linea))
                prev = "{"
                continue
            if e:
                errs.append(e)
                break
            prev = "x"
            continue
        if c in "([{":
            pila.append((c, linea))
        elif c in ")]}":
            if c == "}" and pila and pila[-1][0] == "${":   # fin de ${…}: se sigue dentro de la plantilla
                pila.pop()
                i, linea, e = _seguir_plantilla(code, i + 1, linea)
                if e == "${":
                    pila.append(("${", linea))
                    prev = "{"
                    continue
                if e:
                    errs.append(e)
                    break
                prev = "x"
                continue
            if not pila or pila[-1][0] != cierre[c]:
                errs.append(f"«{c}» de la línea {linea} no cierra nada" + (f" (está abierto «{pila[-1][0]}» de la línea {pila[-1][1]})" if pila else ""))
                break
            pila.pop()
        prev = c if not (c.isalnum() or c in "_$") else ("" if code[max(0, i - 6):i + 1].endswith("return") else "x")
        i += 1
    if not errs and pila:
        k, ln = pila[-1]
        errs.append(f"«{'${' if k == '${' else k}» de la línea {ln} sin cerrar")
    return errs


def _seguir_plantilla(code: str, i: int, linea: int):
    """Continúa una plantilla `…` tras el cierre de ${…}. Devuelve (índice, línea, error | '${' | None)."""
    n = len(code)
    while i < n:
        c = code[i]
        if c == "\\":
            if i + 1 < n and code[i + 1] == "\n":
                linea += 1
            i += 2
            continue
        if c == "\n":
            linea += 1
        elif c == "`":
            return i + 1, linea, None
        elif c == "$" and i + 1 < n and code[i + 1] == "{":
            return i + 2, linea, "${"
        i += 1
    return i, linea, f"plantilla `…` sin cerrar (línea {linea})"


def js_problemas(code: str, *, usar_node: bool = True) -> list[str]:
    """Errores de sintaxis que impiden ejecutar el script. [] si no se ve ninguno."""
    if not (code or "").strip():
        return []
    if usar_node:
        import shutil
        import subprocess
        import tempfile
        node = shutil.which("node")
        if node:
            from app.platform_support.env import build_child_env
            try:
                with tempfile.TemporaryDirectory(prefix="andromeda-js-") as d:      # HF121-09: se borra también si node se cuelga
                    guion = Path(d) / "script.js"
                    guion.write_text(code, encoding="utf-8")
                    r = subprocess.run([node, "--check", str(guion)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                       timeout=8, env=build_child_env("node-check"))
                if r.returncode == 0:
                    return []
                lineas = [ln for ln in (r.stderr or "").splitlines() if ln.strip()]
                err = next((ln for ln in lineas if "Error" in ln), lineas[-1] if lineas else "error de sintaxis")
                donde = next((ln.rsplit(":", 1)[-1] for ln in lineas if ln.endswith(tuple("0123456789")) and ".js:" in ln), "")
                return [f"{err.strip()}" + (f" (línea {donde} del script)" if donde else "")]
            except Exception:                                    # noqa: BLE001 — sin node, el analizador propio
                pass
    return _js_scan(code)
