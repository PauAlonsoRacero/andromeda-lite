"""page.py — ART2-023: tipo `page` (página interactiva). El contenido es NO CONFIABLE: ver `artifacts/page_kind.py`."""
from __future__ import annotations

import json
import re
from pathlib import Path

from app.artifacts import page_kind as pk
from app.artifacts.kinds import ExportError, Kind, register, safe_name


class Page(Kind):
    name, label, formats = "page", "Página interactiva", ("json", "html")
    create_doc = ("content {html, libs:['andromeda-page'], downloads?, llm?}; sin red. Desde el script: Andromeda.download(nombre, texto) "
                  "(nombre declarado en downloads) y, con llm:true, Andromeda.complete(texto | [{role,content}], {max_tokens}) → Promise<texto> "
                  "con el LLM local")
    templates = {
        "vacia": {"html": "<main style='max-width:60rem;margin:auto;padding:2rem'><h1>Página</h1><p>Contenido.</p></main>", "libs": ["andromeda-page"], "downloads": []},
        "contador": {"html": ("<main><h1>Contador</h1><p>Valor: <span id=\"v\">0</span></p><button id=\"b\">Sumar</button>"
                              "<script>var n=0;document.getElementById('b').addEventListener('click',function(){n+=1;document.getElementById('v').textContent=n})</script></main>"),
                     "libs": ["andromeda-page"], "downloads": []},
        # 15-dic: página que usa el LLM local (`Andromeda.complete`, como window.claude.complete). Exige declarar `llm: true`.
        "asistente": {"html": ("<main><h1>Asistente</h1><textarea id=\"q\" rows=\"3\" style=\"width:100%\"></textarea>"
                               "<button id=\"b\">Preguntar</button><pre id=\"r\" style=\"white-space:pre-wrap\"></pre>"
                               "<script>document.getElementById('b').addEventListener('click',function(){var r=document.getElementById('r');r.textContent='…';"
                               "Andromeda.complete(document.getElementById('q').value,{max_tokens:400}).then(function(t){r.textContent=t})"
                               ".catch(function(e){r.textContent='Error: '+e.message})})</script></main>"),
                      "libs": ["andromeda-page"], "downloads": [], "llm": True},
        "empty": {"html": "", "libs": ["andromeda-page"], "downloads": []},
    }

    def validate(self, content) -> dict:
        try:
            return pk.validate_content(content)
        except pk.PageError as exc:
            raise ValueError(str(exc)) from exc

    def export(self, art: dict, fmt: str, directory: Path):
        self._check_fmt(fmt)
        name = safe_name(art["title"], fmt)
        if fmt != "json" and not art["content"]["html"].strip():
            raise ExportError("la página está vacía: crea su contenido antes de exportar")
        if fmt == "json":
            return json.dumps(art["content"], ensure_ascii=False, indent=1).encode("utf-8"), "application/json", name
        data = pk.build_document(art["content"], None, inert=True).encode("utf-8")
        if b"<script nonce" in data:
            raise ExportError("la exportación inerte no debe llevar scripts activos")
        from app.artifacts import export_fidelity
        declared = ["scripts no incluidos: la página exportada es inerte (sin interactividad)"] if re.search(r"<script", str(art["content"].get("html", "")), re.I) else []
        export_fidelity.finish("page", art["content"], "html", data, declared=declared, extra_texts=_visible_lines(str(art["content"].get("html", ""))))
        return data, "text/html; charset=utf-8", name


def _visible_lines(html: str) -> list[str]:
    """Líneas de texto visible del HTML de origen (sin script/style): deben estar en la exportación."""
    try:
        from lxml import html as lh
        root = lh.fromstring("<div>" + html + "</div>")
        for bad in root.xpath("//script|//style"):
            bad.getparent().remove(bad)
        return [t.strip() for t in root.text_content().splitlines() if len(t.strip()) >= 3][:200]
    except Exception:                                                     # noqa: BLE001 — HTML roto: la exportación no se bloquea por eso
        return []


register(Page())
