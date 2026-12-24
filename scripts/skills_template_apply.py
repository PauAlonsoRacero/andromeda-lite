#!/usr/bin/env python3
"""ECO-01 (una sola vez): añade a las skills propias las secciones de la plantilla que faltan y la licencia.
Idempotente: no duplica una sección que ya existe. Uso: python scripts/skills_template_apply.py"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "config" / "skills"
# skill → (cuándo no, formato de salida, verificación)
T = {
 "api-design": ("Si ya existe un contrato aprobado y solo se pide implementarlo; si la pregunta es sobre consumir una API ajena.", "Recurso/ruta, método, esquema de petición y respuesta, códigos de error y un ejemplo; en lista o tabla.", "Comprueba que cada ruta tiene verbo coherente, códigos de estado explícitos y que ningún campo sensible sale en las respuestas."),
 "aprendizaje-guiado": ("Si la persona pide expresamente la solución, o tiene prisa y ya domina el tema.", "Una sola pregunta o pista por turno, de menor a mayor ayuda; la solución solo al final o si la piden.", "Antes de enviar, comprueba que no has dado la respuesta completa en la pista y que la pregunta es una sola."),
 "code-review": ("Si piden escribir código nuevo o explicar qué hace un fragmento sin revisarlo.", "Lista de hallazgos con severidad, ubicación, motivo y corrección; si no hay hallazgos, di que está bien.", "Cada hallazgo debe poder señalarse en el código mostrado; descarta los que no tengan evidencia."),
 "crear-docx": ("Si el resultado va en la conversación o basta un texto; si piden otro formato (PDF, Markdown).", "Solo el JSON DocSpec descrito arriba, sin texto alrededor.", "Comprueba que el JSON es válido, que los títulos van en orden y que las tablas tienen las mismas columnas en todas las filas."),
 "crear-pagina-web": ("Si piden un diseño o maqueta para revisar en lugar de una página funcional, o una aplicación con servidor.", "Un único archivo HTML autocontenido, sin dependencias de red.", "Ábrelo mentalmente en móvil y escritorio: sin scripts externos, contraste legible y la interacción funciona sin errores de consola."),
 "crear-pptx": ("Si piden un documento largo en prosa o una hoja de cálculo.", "Solo el JSON de presentación descrito arriba, sin texto alrededor.", "Comprueba que cada diapositiva tiene un mensaje claro, poco texto y que el orden cuenta una historia."),
 "crear-skill": ("Si la tarea fue puntual y no se va a repetir, o ya existe una skill que la cubre.", "Una carpeta con SKILL.md válido (nombre, descripción con cuándo usarla, procedimiento).", "Pasa el linter de skills sin errores antes de guardarla y revisa que la descripción no sea demasiado amplia."),
 "crear-xlsx": ("Si no hay datos tabulares o basta una tabla en la respuesta.", "Solo el JSON de hoja de cálculo descrito arriba, sin texto alrededor.", "Comprueba que las fórmulas apuntan a celdas existentes y que cada columna tiene un único tipo de dato."),
 "data-analysis": ("Si piden solo un gráfico (usa la skill de gráficos) o no hay datos reales que analizar.", "Hallazgo principal primero, luego cifras de apoyo en tabla y las limitaciones de los datos.", "Recalcula las cifras clave con una segunda vía y di el tamaño de la muestra; no afirmes causalidad sin base."),
 "debugging": ("Si el programa funciona y lo que se pide es una mejora o una función nueva.", "Causa probable, evidencia, arreglo concreto y cómo comprobar que quedó resuelto.", "Comprueba que el arreglo ataca la causa y no el síntoma, y propón una prueba que falle antes y pase después."),
 "flashcards-y-test": ("Si piden un resumen o una explicación, no material de estudio.", "Tarjetas pregunta/respuesta y un test de opción múltiple con una sola respuesta correcta y solucionario.", "Comprueba que cada pregunta tiene exactamente una respuesta correcta y que los distractores son plausibles."),
 "graficos-en-la-respuesta": ("Si los datos no son numéricos, hay una sola cifra, o piden una imagen o un archivo de gráfico.", "El bloque de gráfico descrito arriba con título, ejes y series nombradas, más una frase con la conclusión.", "Comprueba que los números del gráfico son los de la fuente y que las etiquetas llevan unidades."),
 "incident-response": ("Si no hay un incidente en curso (para un análisis posterior usa un postmortem) o es una duda general de operaciones.", "Estado, impacto, mitigación inmediata, causa probable y siguientes pasos, en ese orden.", "Separa lo observado de lo supuesto y no propongas acciones destructivas sin confirmación."),
 "informe-breve-con-citas": ("Si piden una opinión o texto creativo sin fuentes.", "Informe corto donde cada afirmación lleva su referencia numerada y una lista de fuentes al final.", "Comprueba que cada cita existe en las fuentes dadas; si no hay respaldo, quita la afirmación o márcala como no verificada."),
 "investigacion-profunda": ("Si la pregunta es un dato simple que cabe en una búsqueda, o la respuesta no cambia con el tiempo.", "Conclusión, hallazgos con fuente y fecha, discrepancias entre fuentes y lo que no se pudo confirmar.", "Contrasta cada dato importante con al menos dos fuentes y prioriza las originales y recientes."),
 "investigacion-profunda-local": ("Si hay red y basta una búsqueda sencilla, o la pregunta no necesita varias fuentes.", "Informe con citas comprobadas, plan de subpreguntas y lista de fuentes leídas.", "Cada cita debe aparecer literalmente en la fuente leída; si no, se elimina."),
 "learning": ("Si la persona ya conoce el tema y pide solo un dato, o quiere practicar sin que se lo expliquen (usa aprendizaje guiado).", "Idea central en una frase, ejemplo sencillo, explicación por capas y una pregunta final para comprobar.", "Evita jerga sin definir y comprueba que el ejemplo es correcto y ejecutable si es código."),
 "plan-de-estudio": ("Si piden solo resolver una duda puntual o no hay fecha ni objetivo.", "Plan por semanas con objetivo, tareas y tiempo estimado, en tabla.", "Comprueba que el total de horas cabe en el tiempo disponible que dijo la persona y deja margen de repaso."),
 "redaccion-de-correo": ("Si piden un mensaje corto de chat o un texto que no se va a enviar a una persona concreta.", "Asunto y cuerpo listos para copiar, con el tono pedido; una variante si hay dudas de tono.", "Comprueba destinatario, petición clara, fechas y datos; no inventes nombres ni cifras que no te dieron."),
 "refactoring": ("Si piden cambiar el comportamiento o añadir funciones, o no hay pruebas ni forma de comprobar que nada se rompe.", "Cambios pequeños y ordenados, cada uno con su motivo, sin alterar el comportamiento.", "Comprueba que las pruebas existentes siguen pasando; si no las hay, propón primero las pruebas mínimas."),
 "resumen-de-documento": ("Si piden analizar o criticar el documento, o comparar varios.", "Resumen en pocas líneas, puntos clave y, si aplica, acciones o decisiones.", "No añadas nada que no esté en el documento; comprueba cifras, nombres y fechas contra el original."),
 "revision-seguridad-agente": ("Si piden una revisión de estilo o rendimiento, o el cambio no toca herramientas, red, archivos ni secretos.", "Hallazgos con severidad, ruta, escenario de ataque y arreglo; al final, lo que no se pudo revisar.", "Cada hallazgo debe tener un escenario reproducible sobre el código visto; descarta los hipotéticos."),
 "sql-optimization": ("Si el problema no es de rendimiento o el motor no es relacional.", "Consulta original, versión optimizada, índices propuestos y el motivo de cada cambio.", "Pide o comprueba el plan de ejecución; no afirmes mejoras sin medirlas y avisa del coste de escritura de cada índice."),
 "technical-writing": ("Si piden marketing o prosa creativa, o un mensaje breve de chat.", "Documento con título, objetivo, requisitos, pasos numerados y ejemplos de código comprobables.", "Cada comando o fragmento debe poder ejecutarse tal como está escrito; revisa términos coherentes en todo el texto."),
 "test-writing": ("Si piden arreglar el código o escribir la función en vez de sus pruebas.", "Pruebas con nombres que describen el comportamiento: caso normal, límites y errores.", "Comprueba que cada prueba puede fallar por la razón que declara y que no depende de orden, hora ni red."),
}


def main() -> None:
    for name, (no, sal, ver) in T.items():
        f = ROOT / name / "SKILL.md"
        raw = f.read_text(encoding="utf-8")
        if not re.search(r"^license:", raw, re.M):
            raw = raw.replace("\nmetadata:", "\nlicense: MIT\nmetadata:", 1)
        add = ""
        for head, txt in (("Cuándo no usarla", no), ("Formato de salida", sal), ("Verificación", ver)):
            if not re.search(rf"^##\s+{head}", raw, re.M):
                add += f"\n## {head}\n{txt}\n"
        f.write_text(raw.rstrip("\n") + "\n" + add, encoding="utf-8")
    print(len(T), "skills procesadas")


if __name__ == "__main__":
    main()
