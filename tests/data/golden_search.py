"""Conjunto dorado de búsqueda (1.4): corpus pequeño de documentos técnicos en español y consultas con su fragmento correcto.
Las consultas mezclan: palabras exactas, paráfrasis parciales, preguntas largas con ruido y términos que aparecen en
varios documentos (donde BM25 solo se confunde)."""

DOCS = {
    "docs/backup.md": """# Copias de seguridad
## Frecuencia
Las copias de seguridad de la base de datos se hacen cada noche a las 03:00 y se conservan 14 días.
## Restaurar
Para restaurar una copia se detiene el servicio, se descomprime el archivo .tar.gz en la carpeta de datos y se vuelve a arrancar.
## Cifrado
Las copias se cifran con una clave guardada fuera del servidor; sin esa clave no se pueden restaurar.
""",
    "docs/permisos.md": """# Permisos del agente
## Modo plan
En modo plan el agente solo puede leer archivos y proponer cambios; nunca escribe ni ejecuta comandos.
## Aprobaciones
Cada acción con efectos (escribir un archivo, ejecutar un comando) pide aprobación al usuario antes de ejecutarse.
## Contenido externo
Si el agente lee una página web, el resto del turno se marca como contaminado y toda acción con efectos vuelve a pedir permiso.
""",
    "docs/modelos.md": """# Modelos locales
## Elegir modelo
Para equipos con 8 GB de memoria conviene un modelo de 7B cuantizado; con 16 GB se puede usar uno de 14B.
## Contexto
El tamaño de contexto (num_ctx) se fija al arrancar según la memoria libre; un contexto grande consume más memoria.
## Herramientas
No todos los modelos llaman bien a las herramientas; la prueba de fiabilidad lanza doce llamadas sintéticas y puntúa el resultado.
""",
    "docs/red.md": """# Red y privacidad
## Sin conexión
Por defecto Andromeda no sale a internet: la búsqueda web y la lectura de URL están desactivadas hasta que se activan.
## Servidor local
El servidor escucha solo en 127.0.0.1 y exige un token en cada petición; otros equipos de la red no pueden conectarse.
## Telemetría
No se envía telemetría. Los registros de diagnóstico se quedan en la carpeta de datos del usuario.
""",
    "docs/memoria.md": """# Memoria
## Qué se guarda
La memoria guarda hechos estables sobre el usuario, como su ciudad o sus preferencias de formato, no el contenido de cada conversación.
## Borrar
Cualquier recuerdo se puede borrar desde el panel de memoria; al borrarlo desaparece también del índice de búsqueda.
## Incógnito
En una conversación incógnito no se lee ni se escribe memoria y el plan no se guarda en disco.
""",
    "docs/instalar.md": """# Instalación
## Linux
En Linux se instala con el script de instalación, que crea un entorno virtual y un lanzador en el menú.
## Windows
En Windows se usa el instalador .exe; si SmartScreen avisa, hay que pulsar «Más información» y «Ejecutar de todas formas».
## Actualizar
Para actualizar se descarga la versión nueva encima; los datos del usuario no se tocan.
""",
}

CASES = [
    {"query": "¿cada cuánto se hacen las copias de seguridad?", "gold": ["03:00"]},
    {"query": "cómo restaurar una copia", "gold": ["tar.gz"]},
    {"query": "por qué no puedo restaurar si perdí la clave", "gold": ["clave guardada fuera"]},
    {"query": "puede el agente escribir archivos en modo plan", "gold": ["modo plan el agente solo puede leer"]},
    {"query": "pide permiso antes de ejecutar un comando", "gold": ["pide aprobación"]},
    {"query": "qué pasa tras leer una página web con las acciones con efectos", "gold": ["contaminado"]},
    {"query": "qué modelo me conviene con 8 GB de memoria", "gold": ["7B cuantizado"]},
    {"query": "cómo se decide num_ctx", "gold": ["memoria libre"]},
    {"query": "cómo se comprueba si un modelo llama bien a las herramientas", "gold": ["doce llamadas sintéticas"]},
    {"query": "se conecta a internet por defecto", "gold": ["no sale a internet"]},
    {"query": "pueden conectarse otros equipos de mi red al servidor", "gold": ["127.0.0.1"]},
    {"query": "se envía telemetría", "gold": ["No se envía telemetría"]},
    {"query": "qué guarda la memoria sobre mí", "gold": ["hechos estables"]},
    {"query": "cómo borro un recuerdo", "gold": ["panel de memoria"]},
    {"query": "el modo incógnito guarda memoria", "gold": ["incógnito no se lee ni se escribe memoria"]},
    {"query": "instalar en linux", "gold": ["script de instalación"]},
    {"query": "SmartScreen me avisa al instalar", "gold": ["Ejecutar de todas formas"]},
    {"query": "se pierden mis datos al actualizar", "gold": ["datos del usuario no se tocan"]},
    {"query": "cuántos días se guardan las copias", "gold": ["14 días"]},
    {"query": "un contexto grande gasta más memoria", "gold": ["contexto grande consume"]},
    # ambiguas: la palabra clave aparece en varios documentos
    {"query": "la memoria del equipo para un modelo grande", "gold": ["contexto grande consume"]},
    {"query": "borrar copia de seguridad cifrada sin clave", "gold": ["clave guardada fuera"]},
    {"query": "leer archivos sin escribir nada", "gold": ["modo plan el agente solo puede leer"]},
    {"query": "dónde se quedan los registros de diagnóstico", "gold": ["carpeta de datos del usuario"]},
    {"query": "cuánta memoria necesito para 14B", "gold": ["16 GB"]},
    {"query": "qué se borra del índice al borrar un recuerdo", "gold": ["desaparece también del índice"]},
]

# Paráfrasis sin palabras en común con el fragmento: solo un buscador semántico las encuentra.
SEMANTIC_CASES = [
    {"query": "dónde van mis ficheros de volcado nocturno", "gold": ["03:00"]},
    {"query": "puede alguien de fuera entrar a mi ordenador", "gold": ["127.0.0.1"]},
]
