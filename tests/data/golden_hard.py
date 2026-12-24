"""Conjunto dorado DIFÍCIL (1.4): consultas cuyas palabras apuntan a un fragmento equivocado (señuelo) o que no comparten
palabras con el correcto. Aquí BM25 no basta y un reordenador con modelo tiene margen de mejora; en el conjunto fácil
(golden_search.py) BM25 ya acierta casi todo y no se puede medir ninguna mejora.
Escrito a mano y pequeño: es una red de seguridad para el mecanismo, no una medida de calidad con modelos reales."""

DOCS = {
    "docs/limites.md": """# Límites de uso
## Peticiones
Cada token puede hacer 60 peticiones por minuto; al superar ese ritmo el servidor responde con el código 429 y hay que esperar.
## Tamaño de archivos
Los archivos adjuntos no pueden pasar de 25 MB; los más grandes se rechazan antes de leerlos.
## Conversaciones largas
Cuando una conversación supera el contexto del modelo, los mensajes más antiguos se resumen para que quepan.
""",
    "docs/permisos2.md": """# Aprobaciones
## Peticiones de aprobación
Las peticiones de aprobación caducan a los cinco minutos si nadie responde y la acción se cancela.
## Aprobar siempre
El usuario puede aprobar siempre una herramienta concreta en un proyecto; la concesión se guarda por proyecto y se puede revocar.
""",
    "docs/errores.md": """# Errores frecuentes
## El modelo no responde
Si el modelo no responde, comprueba que Ollama está en marcha y que el modelo está descargado; la barra de estado lo indica.
## Memoria insuficiente
Si el sistema se queda sin memoria al cargar un modelo, se baja el contexto automáticamente y se avisa en el chat.
## Disco lleno
Con el disco lleno la app sigue funcionando pero no puede guardar conversaciones ni copias.
""",
    "docs/exportar.md": """# Exportar
## Formatos
Una conversación se exporta a markdown, a PDF o a JSON desde el menú de la conversación.
## Importar
Se pueden importar conversaciones desde un JSON exportado antes; las repetidas se omiten.
## Privacidad al exportar
Al exportar no se incluyen las claves ni los tokens guardados en el llavero del sistema.
""",
    "docs/agente2.md": """# Agente
## Deshacer
Cada cambio de archivo del agente crea un punto de control; se puede restaurar el estado anterior desde el panel de cambios.
## Límite de pasos
El agente se detiene tras 25 pasos por tarea para evitar bucles; se puede reanudar con un mensaje.
## Plan
El plan aprobado se guarda y se reutiliza si la tarea se interrumpe.
""",
    "docs/voz.md": """# Voz
## Dictado
El dictado usa un modelo de transcripción local; el audio no sale del equipo y se descarta al terminar.
## Lectura en voz alta
La lectura usa las voces instaladas en el sistema; no se descargan voces de internet.
""",
}

CASES = [
    # el señuelo comparte palabras («peticiones», «memoria», «límite», «modelo», «archivos»)
    {"query": "qué pasa si mando demasiadas solicitudes seguidas", "gold": ["código 429"]},
    {"query": "cuánto tarda en caducar una petición sin responder", "gold": ["cinco minutos"]},
    {"query": "me falla al cargar un modelo grande y no tengo RAM", "gold": ["se baja el contexto automáticamente"]},
    {"query": "puedo subir un vídeo pesado como adjunto", "gold": ["25 MB"]},
    {"query": "qué hace con una charla que ya no cabe", "gold": ["se resumen para que quepan"]},
    {"query": "se puede volver atrás tras una edición del agente", "gold": ["punto de control"]},
    {"query": "cuántas acciones hace el agente antes de pararse", "gold": ["25 pasos"]},
    {"query": "se envían mis grabaciones a algún servidor", "gold": ["el audio no sale del equipo"]},
    {"query": "puedo descargar nuevas voces para que me lea", "gold": ["no se descargan voces"]},
    {"query": "salen mis contraseñas en el archivo exportado", "gold": ["no se incluyen las claves"]},
    {"query": "quiero que no me vuelva a preguntar por esta herramienta", "gold": ["aprobar siempre"]},
    {"query": "qué veo si Ollama está apagado", "gold": ["comprueba que Ollama está en marcha"]},
    {"query": "puedo guardar la charla en un fichero de texto plano", "gold": ["markdown, a PDF o a JSON"]},
    {"query": "qué ocurre con los duplicados al traer conversaciones antiguas", "gold": ["las repetidas se omiten"]},
    {"query": "y si no queda espacio en el ordenador", "gold": ["Con el disco lleno"]},
    {"query": "se acuerda del plan si se corta la tarea", "gold": ["se guarda y se reutiliza"]},
]
