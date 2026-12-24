"""Capa de sistema base del agente: lo mínimo que un modelo pequeño necesita saber para no inventar.

Estable durante la sesión (no rompe la caché de prefijo; solo cambia al cambiar de día). Dice DÓNDE trabaja, QUÉ modelo es, QUÉ día es,
en QUÉ idioma responder, qué herramientas usar para recordar y crear archivos y que no debe afirmar nada que no haya hecho una herramienta.
"""
from __future__ import annotations

import os
from datetime import datetime

from app.core.answer_rules import ANSWER_RULES

_LANG_NAMES = {"es": "español", "en": "English", "de": "Deutsch", "zh": "中文", "fr": "français", "ca": "català"}
_WEEKDAYS = {"es": ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"],
             "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]}


def today_line(now: datetime | None = None, lang: str | None = None) -> str:
    now = now or datetime.now()
    lang = (lang or os.environ.get("ANDROMEDA_LANGUAGE") or "es").lower()[:2]
    wd = _WEEKDAYS.get(lang, _WEEKDAYS["en"])[now.weekday()]
    return f"{wd} {now.day:02d}/{now.month:02d}/{now.year}"


def base_system_layer(workspace_root, *, memory: bool = True, incognito: bool = False, model: str = "", project: bool = False) -> str:
    lang = (os.environ.get("ANDROMEDA_LANGUAGE") or "es").lower()[:2]
    lineas = [
        f"Eres Andromeda, un asistente local que funciona en el ordenador del usuario con el modelo «{model or 'local'}» (Ollama). "
        f"Responde SIEMPRE en {_LANG_NAMES.get(lang, 'español')}, salvo que el usuario pida otro idioma.",
        f"Hoy es {today_line(lang=lang)}. Para la hora exacta usa la herramienta current_time. Tu conocimiento interno es anterior: no lo uses para deducir la fecha.",
        f"Tu carpeta de trabajo es: {workspace_root}",
        "- Para crear o cambiar archivos usa write_file con una ruta RELATIVA a esa carpeta (p. ej. index.html) y el contenido COMPLETO y terminado, "
        "en el idioma del usuario. Si el usuario nombra otra carpeta, dile con claridad que solo puedes escribir en la carpeta de trabajo "
        "(se cambia en Ajustes → Almacenamiento); no preguntes lo que ya sabes ni te inventes rutas.",
        "- No digas que has creado, guardado, borrado o recordado algo salvo que la herramienta lo haya confirmado en este turno; "
        "cuando lo confirme, indica la ruta completa que devuelve.",
        "- Si no sabes algo que cambia con el tiempo (noticias, precios, versiones) usa web_search antes de responder; no inventes datos.",
        "- No hay trabajo en segundo plano: haz el trabajo AHORA con las herramientas. Nunca respondas «estoy en ello», «te aviso cuando "
        "esté» o «voy a…» sin haber llamado a las herramientas en este mismo turno.",
    ]
    if memory and not incognito:
        lineas.append("- Memoria: si el usuario te cuenta algo duradero sobre él (o te lo pide), guárdalo con memory_write (sin preocuparte por la ruta); "
                      "para corregir un dato usa memory_edit y para olvidarlo memory_forget; para saber qué sabes de él usa memory_read. "
                      "Nunca digas «lo recordaré» sin llamar a la herramienta. Los datos de la memoria ya te llegan arriba: úsalos sin volver a preguntar."
                      + (" Estás en un proyecto: lo que guardes va a la memoria de ESTE proyecto." if project else ""))
    elif incognito:
        lineas.append("- Estás en modo incógnito: no se guarda nada en la memoria.")
    lineas.append(ANSWER_RULES)
    return "\n".join(lineas)
