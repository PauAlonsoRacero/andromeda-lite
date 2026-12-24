"""Catálogo SINTÉTICO y tareas en español para el banco de herramientas bajo demanda (Fase 13 · H1).

HONESTIDAD: el catálogo imita la forma (nombres, descripciones, esquemas) de los 10 conectores, pero NO es la lista real que
publican sus servidores (no hay red ni los servidores aquí). Las cifras de tokens son la ESTIMACIÓN de 4 car./token, no el
contador del servidor de Ollama. Con él solo se mide la SELECCIÓN y el coste de los esquemas, no el éxito de un modelo.
"""
from __future__ import annotations

import types


def _t(server, name, desc, props, required=()):
    return types.SimpleNamespace(
        name=name, description=desc, server_id=server, annotations={},
        input_schema={"type": "object", "properties": {k: {"type": v[0], "description": v[1]} for k, v in props.items()}, "required": list(required)})


S = ("string",)
CATALOG = [
    _t("git", "git_status", "Muestra el estado del repositorio Git: archivos modificados y en preparación.", {"repo_path": (*S, "Ruta del repositorio")}, ["repo_path"]),
    _t("git", "git_log", "Muestra el historial de commits del repositorio.", {"repo_path": (*S, "Ruta"), "max_count": ("integer", "Máximo de commits")}, ["repo_path"]),
    _t("git", "git_diff", "Muestra las diferencias entre ramas o commits.", {"repo_path": (*S, "Ruta"), "target": (*S, "Rama o commit")}, ["repo_path", "target"]),
    _t("git", "git_commit", "Registra los cambios preparados en un commit con un mensaje.", {"repo_path": (*S, "Ruta"), "message": (*S, "Mensaje")}, ["repo_path", "message"]),
    _t("git", "git_branch", "Lista, crea o cambia de rama.", {"repo_path": (*S, "Ruta"), "name": (*S, "Nombre de la rama")}, ["repo_path"]),
    _t("pandoc", "convert_contents", "Convierte documentos entre formatos: markdown, html, docx, pdf, latex.", {"contents": (*S, "Texto"), "output_format": (*S, "Formato de salida"), "output_file": (*S, "Archivo")}, ["output_format"]),
    _t("gmail", "search_emails", "Busca correos electrónicos en Gmail con una consulta.", {"query": (*S, "Consulta de búsqueda"), "max_results": ("integer", "Máximo")}, ["query"]),
    _t("gmail", "read_email", "Lee el contenido de un correo electrónico por su id.", {"id": (*S, "Id del correo")}, ["id"]),
    _t("gmail", "send_email", "Envía un correo electrónico desde Gmail.", {"to": (*S, "Destinatario"), "subject": (*S, "Asunto"), "body": (*S, "Cuerpo")}, ["to", "subject", "body"]),
    _t("gmail", "draft_email", "Crea un borrador de correo electrónico en Gmail.", {"to": (*S, "Destinatario"), "subject": (*S, "Asunto"), "body": (*S, "Cuerpo")}, ["to", "subject", "body"]),
    _t("google-calendar", "list_events", "Lista los eventos del calendario de Google en un rango de fechas.", {"time_min": (*S, "Inicio ISO"), "time_max": (*S, "Fin ISO")}, ["time_min"]),
    _t("google-calendar", "create_event", "Crea un evento en el calendario de Google.", {"summary": (*S, "Título"), "start": (*S, "Inicio"), "end": (*S, "Fin"), "attendees": ("array", "Asistentes")}, ["summary", "start", "end"]),
    _t("google-calendar", "delete_event", "Elimina un evento del calendario de Google.", {"event_id": (*S, "Id del evento")}, ["event_id"]),
    _t("linear", "list_issues", "Lista las incidencias (issues) de Linear con filtros.", {"team": (*S, "Equipo"), "state": (*S, "Estado")}),
    _t("linear", "create_issue", "Crea una incidencia nueva en Linear.", {"title": (*S, "Título"), "description": (*S, "Descripción"), "team": (*S, "Equipo")}, ["title", "team"]),
    _t("linear", "update_issue", "Actualiza el estado o la asignación de una incidencia de Linear.", {"id": (*S, "Id"), "state": (*S, "Estado"), "assignee": (*S, "Responsable")}, ["id"]),
    _t("notion", "search_pages", "Busca páginas en Notion por texto.", {"query": (*S, "Texto")}, ["query"]),
    _t("notion", "create_page", "Crea una página nueva en Notion.", {"title": (*S, "Título"), "content": (*S, "Contenido")}, ["title"]),
    _t("notion", "append_block", "Añade un bloque de texto al final de una página de Notion.", {"page_id": (*S, "Id de la página"), "text": (*S, "Texto")}, ["page_id", "text"]),
    _t("figma", "get_file", "Obtiene la estructura de un archivo de Figma por su clave.", {"file_key": (*S, "Clave")}, ["file_key"]),
    _t("figma", "export_node", "Exporta un nodo de Figma como imagen PNG o SVG.", {"file_key": (*S, "Clave"), "node_id": (*S, "Nodo"), "format": (*S, "png|svg")}, ["file_key", "node_id"]),
    _t("aws", "describe_instances", "Describe las instancias EC2 de una región (solo lectura).", {"region": (*S, "Región")}),
    _t("aws", "list_buckets", "Lista los buckets de S3 de la cuenta (solo lectura).", {}),
    _t("aws", "get_caller_identity", "Devuelve la identidad AWS con la que se ejecutan los comandos.", {}),
    _t("playwright", "browser_navigate", "Abre una URL en el navegador.", {"url": (*S, "URL")}, ["url"]),
    _t("playwright", "browser_click", "Hace clic en un elemento de la página abierta.", {"selector": (*S, "Selector")}, ["selector"]),
    _t("playwright", "browser_screenshot", "Captura la página abierta como imagen.", {"full_page": ("boolean", "Página completa")}),
    _t("obsidian", "search_notes", "Busca notas en la bóveda de Obsidian.", {"query": (*S, "Texto")}, ["query"]),
    _t("obsidian", "read_note", "Lee una nota de Obsidian por su ruta.", {"path": (*S, "Ruta de la nota")}, ["path"]),
    _t("time", "get_current_time", "Devuelve la hora actual en una zona horaria.", {"timezone": (*S, "Zona horaria IANA")}),
    _t("fetch", "fetch", "Descarga una URL de internet y extrae su contenido.", {"url": (*S, "URL")}, ["url"]),
]

# (mensaje, herramientas aceptables | None si no hace falta ninguna)
TASKS = [
    ("¿Qué archivos he modificado en el repositorio?", {"git_status"}),
    ("enséñame los últimos commits del repo", {"git_log"}),
    ("qué cambió entre main y mi rama", {"git_diff"}),
    ("haz un commit con el mensaje «arreglo del login»", {"git_commit"}),
    ("cambia a la rama develop", {"git_branch"}),
    ("pasa este texto de markdown a docx", {"convert_contents"}),
    ("convierte el informe a pdf", {"convert_contents"}),
    ("busca los correos de Marta sobre la factura", {"search_emails"}),
    ("lee el correo con id 18f3a", {"read_email"}),
    ("envíale un correo a Pau con el resumen", {"send_email", "draft_email"}),
    ("prepárame un borrador de correo para el banco", {"draft_email"}),
    ("¿qué eventos tengo mañana en el calendario?", {"list_events"}),
    ("crea una reunión el viernes a las 10 con Ana", {"create_event"}),
    ("borra el evento de la comida del lunes", {"delete_event"}),
    ("lista las incidencias abiertas del equipo backend", {"list_issues"}),
    ("crea una incidencia por el fallo del login", {"create_issue"}),
    ("pasa la incidencia ENG-12 a hecha", {"update_issue"}),
    ("busca en Notion la página de onboarding", {"search_pages"}),
    ("crea una página en Notion con las actas", {"create_page"}),
    ("añade esta frase a la página de objetivos de Notion", {"append_block"}),
    ("dame la estructura del archivo de Figma abc123", {"get_file"}),
    ("exporta el nodo 12:4 como svg", {"export_node"}),
    ("¿qué instancias EC2 tengo en eu-west-1?", {"describe_instances"}),
    ("lista mis buckets de S3", {"list_buckets"}),
    ("con qué identidad estoy en AWS", {"get_caller_identity"}),
    ("abre https://example.com y hazme una captura", {"browser_navigate", "browser_screenshot"}),
    ("busca en mis notas de Obsidian lo de MLOps", {"search_notes"}),
    ("lee la nota diario/2026-10-29", {"read_note"}),
    ("dime la hora en Tokio", {"get_current_time"}),
    ("lee https://example.com/articulo y resúmelo", {"fetch"}),
    # abstenerse
    ("hola, ¿qué tal estás?", None),
    ("explícame qué es un puntero en C", None),
    ("escribe un poema corto sobre el mar", None),
    ("qué es el DCA y cuándo conviene", None),
    ("busca en internet cuándo sale el nuevo iPhone", None),
    ("traduce «good morning» al catalán", None),
]


def catalogo_grande(n: int):
    """CATALOG + `n` herramientas SINTÉTICAS de relleno de otros dominios (para probar catálogos de 100+ herramientas, como los de
    un usuario con muchos conectores). Los nombres evitan las palabras de las tareas para no crear falsos aciertos."""
    dominios = ["inventario", "facturacion", "nominas", "logistica", "almacen", "flota", "contratos", "tickets", "encuestas", "reservas",
                "telemetria", "alertas", "cuadros", "clientes", "pedidos", "proveedores", "auditoria", "licencias", "activos", "turnos"]
    acciones = [("list", "Lista", {"filtro": ("string", "Filtro")}), ("get", "Obtiene el detalle de", {"id": ("string", "Identificador")}),
                ("create", "Crea un registro de", {"datos": ("string", "Datos")}), ("update", "Modifica un registro de", {"id": ("string", "Id"), "datos": ("string", "Datos")}),
                ("export", "Exporta a CSV los registros de", {"desde": ("string", "Fecha inicial")})]
    extra = []
    i = 0
    while len(extra) < n:
        d, (a, verbo, props) = dominios[i % len(dominios)], acciones[(i // len(dominios)) % len(acciones)]
        extra.append(_t(f"corp_{d}", f"{a}_{d}", f"{verbo} {d} de la empresa en el sistema interno de {d}.", props, list(props)[:1]))
        i += 1
    return [*CATALOG, *extra]
