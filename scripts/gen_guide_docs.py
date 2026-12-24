#!/usr/bin/env python3
"""gen_guide_docs.py — DOC-02: páginas de la guía de usuario (docs/guia/<idioma>/<tarea>.md) generadas DESDE la guía interna de la app.

Los textos (título, descripción, ejemplo, límite real) salen de frontend/src/i18n/{es,en}.js (claves guide2.*) y la lista de tareas de
frontend/src/services/guidetasks.json: son los MISMOS textos que ve el usuario en Ajustes → Guía, sin copias a mano que se desfasen.
Lo único que se escribe aquí es el esqueleto de cada página (resultado esperado y solución de problemas, por tipo de requisito).

    python scripts/gen_guide_docs.py          # reescribe docs/guia/
    python scripts/gen_guide_docs.py --check  # sale con 1 si docs/guia/ no coincide con la guía interna (lo usa tests/test_v10_doc02_guia.py)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SALIDA = RAIZ / "docs" / "guia"
LANGS = {"es": "Español", "en": "English"}

# Esqueleto por idioma. Se verifica contra el comportamiento real en tests/test_v10_ui06_guia.py (cada herramienta se ejecuta).
T = {
    "es": {"home": "Guía de usuario", "intro": "Una página por tarea. Los textos son los mismos que en la aplicación (Ajustes → Guía). Cada ejemplo se puede copiar tal cual en el chat.",
           "try": "Pruébalo", "needs": "Qué necesitas", "limit": "Límite real", "expect": "Resultado esperado", "fix": "Si no sale como esperas", "back": "← Todas las tareas",
           "none": "Pregúntalo en el chat, sin ejemplo de un clic: sigue la descripción.", "where": "Dónde", "shots": "Capturas: no se incluyen todavía; los pasos se verifican con pruebas automáticas, no con imágenes.",
           "tabs": {"chat": "Chat", "artifacts": "Artefactos", "projects": "Proyectos"}},
    "en": {"home": "User guide", "intro": "One page per task. The texts are the same as in the app (Settings → Guide). Every example can be pasted as-is into the chat.",
           "try": "Try it", "needs": "What you need", "limit": "Real limit", "expect": "Expected result", "fix": "If it doesn't work", "back": "← All tasks",
           "none": "Ask in the chat; there is no one-click example: follow the description.", "where": "Where", "shots": "Screenshots: not included yet; the steps are verified by automated tests, not by images.",
           "tabs": {"chat": "Chat", "artifacts": "Artifacts", "projects": "Projects"}},
}
ESPERADO = {
    "es": {"write_file": "El archivo aparece en tu carpeta de trabajo (el asistente te dice cuál).", "create_presentation": "Se crea un archivo `.pptx` con una diapositiva por apartado.",
           "read_document": "El asistente responde citando partes del documento.", "search_docs": "La respuesta cita fragmentos de los documentos del proyecto.",
           "query_data": "Ves un panel con cada gráfico, su consulta y la fecha de actualización.", "artifact_create": "Aparece un artefacto nuevo en Artefactos → Estudio, con su historial.",
           "artifact_export": "Se genera el archivo exportado y se comprueba que se abre.", "web_search": "Una respuesta con enlaces a las fuentes.",
           "memory_write": "La frase queda guardada en tu memoria (Ajustes → Memoria) y se usa en conversaciones futuras.", "edit_file": "El archivo cambia y se te muestra la diferencia antes de aceptar.",
           "update_plan": "Aparece un plan visible con el paso actual marcado.", "find_files": "Una lista de rutas dentro de tu carpeta de trabajo."},
    "en": {"write_file": "The file appears in your working folder (the assistant tells you which).", "create_presentation": "A `.pptx` file is created with one slide per section.",
           "read_document": "The assistant answers quoting parts of the document.", "search_docs": "The answer quotes passages from the project's documents.",
           "query_data": "You see a panel with every chart, its query and the update date.", "artifact_create": "A new artifact appears in Artifacts → Studio, with its history.",
           "artifact_export": "The exported file is generated and checked to open.", "web_search": "An answer with links to the sources.",
           "memory_write": "The sentence is saved in your memory (Settings → Memory) and used in future conversations.", "edit_file": "The file changes and you are shown the difference before accepting.",
           "update_plan": "A visible plan appears with the current step marked.", "find_files": "A list of paths inside your working folder."},
}
SOLUCION = {
    "es": {"none": ["Activa **Agente** en el chat si la tarea toca archivos.", "Prueba con un modelo más grande o con la etiqueta «fiable» en herramientas: los modelos pequeños fallan más."],
           "file": ["Comprueba que el archivo está adjunto en el chat o dentro de tu carpeta de trabajo (el asistente solo ve eso).", "Si dice que no lo encuentra, escribe la ruta exacta."],
           "project": ["Abre el proyecto y añade documentos antes de preguntar; sin documentos no hay nada que buscar.", "Espera a que termine de indexarlos."],
           "net": ["Comprueba que no estás en modo «Sin red».", "Sin internet no funciona: es una de las pocas cosas que salen de tu equipo."]},
    "en": {"none": ["Turn on **Agent** in the chat if the task touches files.", "Try a larger model or check the “reliable” badge for tools: small models fail more."],
           "file": ["Check the file is attached in the chat or inside your working folder (the assistant only sees that).", "If it says it can't find it, type the exact path."],
           "project": ["Open the project and add documents before asking; with no documents there is nothing to search.", "Wait for indexing to finish."],
           "net": ["Check you are not in “No network” mode.", "It does not work offline: it is one of the few things that leave your computer."]},
}
NEEDS_KEY = {"none": "needs_none", "file": "needs_file", "project": "needs_project", "net": "needs_net"}


def textos(lang: str) -> dict[str, str]:
    t = (RAIZ / f"frontend/src/i18n/{lang}.js").read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"^\s*'(guide2\.[\w]+)':\s*(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*')\s*,?\s*$", t, re.M):
        out[m.group(1)[7:]] = json.loads(m.group(2)) if m.group(2)[0] == '"' else m.group(2)[1:-1].replace("\\'", "'")
    return out


def tareas() -> list[dict]:
    return json.loads((RAIZ / "frontend/src/services/guidetasks.json").read_text(encoding="utf-8"))["tasks"]


def pagina(lang: str, k: dict, tx: dict) -> str:
    t, i = T[lang], k["id"]
    esp = " ".join(ESPERADO[lang][h] for h in k["tools"] if h in ESPERADO[lang])
    pasos = "\n".join(f"- {x}" for x in SOLUCION[lang]["none"] + (SOLUCION[lang][k["needs"]] if k["needs"] != "none" else []))
    ejemplo = f"```text\n{tx[i + '_p']}\n```" if k["prompt"] else t["none"]
    return (f"# {tx[i + '_t']}\n\n{tx[i + '_d']}\n\n**{t['where']}:** {t['tabs'][k['tab']]}\n\n## {t['try']}\n\n{ejemplo}\n\n"
            f"## {t['needs']}\n\n{tx[NEEDS_KEY[k['needs']]]}\n\n## {t['expect']}\n\n{esp}\n\n## {t['limit']}\n\n{tx[i + '_l']}\n\n"
            f"## {t['fix']}\n\n{pasos}\n\n---\n[{t['back']}](README.md)\n")


def generar() -> dict[Path, str]:
    out: dict[Path, str] = {}
    ks = tareas()
    for lang in LANGS:
        tx = textos(lang)
        t = T[lang]
        lista = "\n".join(f"- [{tx[k['id'] + '_t']}]({k['id']}.md) — {tx[k['id'] + '_d'].split('. ')[0].rstrip('.')}." for k in ks)
        otros = " · ".join(f"[{n}](../{c}/README.md)" for c, n in LANGS.items() if c != lang)
        out[SALIDA / lang / "README.md"] = f"# {t['home']}\n\n{t['intro']}\n\n{lista}\n\n{t['shots']}\n\n{otros}\n"
        for k in ks:
            out[SALIDA / lang / f"{k['id']}.md"] = pagina(lang, k, tx)
    out[SALIDA / "README.md"] = "# Guía de usuario / User guide\n\n- [Español](es/README.md)\n- [English](en/README.md)\n\nGenerada desde la guía de la aplicación (`scripts/gen_guide_docs.py`). / Generated from the in-app guide.\n"
    return out


def main(argv=None) -> int:
    paginas = generar()
    if "--check" in (argv if argv is not None else sys.argv[1:]):
        malas = [str(p.relative_to(RAIZ)) for p, c in paginas.items() if not p.exists() or p.read_text(encoding="utf-8") != c]
        sobran = [str(p.relative_to(RAIZ)) for p in SALIDA.rglob("*.md") if p not in paginas] if SALIDA.exists() else []
        for m in malas + sobran:
            print("✗ desfasada o sobrante: " + m)
        return 1 if malas or sobran else 0
    for p, c in paginas.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(c, encoding="utf-8")
    print(f"{len(paginas)} páginas en docs/guia/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
