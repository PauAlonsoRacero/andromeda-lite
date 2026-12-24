#!/usr/bin/env python3
"""ECO-03 (una sola vez): lleva a las skills de los plugins de Andromeda (config/plugins/<id>/skills, NO las de Claude) la plantilla
de ECO-01: secciones «Cuándo no usarla», «Formato de salida», «Verificación» y licencia MIT. Idempotente."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "config" / "plugins"
T = {
 "crear-servidor-mcp": ("Si solo hay que usar un servidor MCP que ya existe, o el servicio ya tiene un conector oficial.", "Estructura del servidor, herramientas con su esquema, instrucciones de ejecución local y un ejemplo de llamada.", "Comprueba que cada herramienta valida sus argumentos, no expone secretos y se puede probar sin red."),
 "explorar-datos": ("Si piden un gráfico ya definido o un análisis estadístico formal.", "Resumen del conjunto de datos (filas, columnas, tipos, nulos), hallazgos y preguntas para seguir.", "Recalcula recuentos y nulos con una segunda vía y di qué columnas no se pudieron interpretar."),
 "visualizacion-de-datos": ("Si los datos no son numéricos o basta una cifra.", "Gráfico elegido con el motivo, ejes y unidades, y una frase con la conclusión.", "Comprueba que los números del gráfico son los de la fuente y que la escala no engaña."),
 "diseno-web": ("Si piden solo arreglar un error o revisar código ya hecho.", "Decisiones de diseño (tipografía, color, espaciado) y el HTML/CSS resultante.", "Revisa contraste, versión móvil y que no hay dependencias de red ni errores de consola."),
 "revision-web": ("Si la página aún no existe o se pide un diseño nuevo desde cero.", "Lista de hallazgos con severidad, ubicación y arreglo propuesto.", "Cada hallazgo debe poder reproducirse en la página mostrada; descarta los que no tengan evidencia."),
 "critica-de-diseno": ("Si piden crear un diseño nuevo en lugar de valorar uno existente.", "Lo que funciona, lo que no y cambios concretos, ordenados por impacto.", "Basa cada crítica en algo visible en el diseño y en un criterio (jerarquía, contraste, consistencia)."),
 "sistema-de-diseno": ("Si es un cambio puntual de estilo sin necesidad de tokens ni componentes compartidos.", "Tokens (color, tipografía, espaciado), componentes y reglas de uso, en tablas.", "Comprueba que cada token se usa al menos una vez y que no hay valores duplicados con otro nombre."),
 "documento-word": ("Si el resultado cabe en la conversación o piden otro formato.", "Esquema del documento y el contenido por secciones, listo para convertirlo.", "Comprueba títulos en orden, tablas con las mismas columnas y que no falta ninguna sección pedida."),
 "hoja-de-calculo": ("Si no hay datos tabulares o basta una tabla en la respuesta.", "Estructura de hojas, columnas con su tipo y fórmulas.", "Comprueba que las fórmulas apuntan a celdas existentes y que cada columna tiene un único tipo de dato."),
 "presentacion": ("Si piden un documento largo en prosa o una hoja de cálculo.", "Esquema de diapositivas con mensaje principal y poco texto en cada una.", "Comprueba que el orden cuenta una historia y que ninguna diapositiva tiene más de una idea."),
 "arquitectura": ("Si la decisión ya está tomada y solo hay que implementarla, o es una duda de sintaxis.", "ADR: título, estado, contexto, decisión, alternativas y consecuencias.", "Comprueba que hay al menos tres alternativas reales y que se dice qué se sacrifica."),
 "checklist-despliegue": ("Si no hay despliegue previsto o se trata de un incidente en curso.", "Lista de comprobaciones ordenada por fase (antes, durante, después) con responsable.", "Cada punto debe poder marcarse como hecho con una evidencia; incluye cómo volver atrás."),
 "revision-seguridad": ("Si piden revisar estilo o rendimiento, o el cambio no toca datos, red ni autenticación.", "Hallazgos con severidad, escenario de ataque y arreglo; al final, lo que no se pudo revisar.", "Cada hallazgo necesita un escenario reproducible sobre el código visto; descarta los hipotéticos."),
 "analisis-de-variaciones": ("Si no hay dos periodos o presupuesto contra el que comparar.", "Tabla de variaciones (importe y %), causas probables y acciones.", "Recalcula las diferencias y comprueba que las partidas suman el total."),
 "revision-de-contrato": ("Si piden asesoramiento legal definitivo o redactar un contrato nuevo.", "Cláusulas relevantes con riesgo, motivo y alternativa; aviso de que no es asesoramiento legal.", "Cita la cláusula exacta de cada hallazgo y marca lo que no se pudo evaluar."),
 "contenido-marketing": ("Si piden un texto técnico o un mensaje interno sin público externo.", "Pieza lista para publicar con titular, cuerpo y llamada a la acción.", "Comprueba que no prometes nada que no esté en los datos dados y que el tono es el pedido."),
 "seo-basico": ("Si piden una estrategia de posicionamiento avanzada o datos de tráfico que no tienes.", "Lista de mejoras de título, descripción, encabezados y enlaces, por prioridad.", "Cada recomendación debe verse en el contenido analizado; no inventes volúmenes de búsqueda."),
 "runbook": ("Si no hay un procedimiento repetible que documentar o se trata de un incidente en curso.", "Procedimiento numerado con comprobaciones, comandos y qué hacer si falla un paso.", "Cada comando debe poder ejecutarse tal como está escrito; marca los destructivos y cómo deshacerlos."),
 "salud-de-servicios": ("Si no hay métricas ni estado de servicios que interpretar.", "Estado por servicio (ok, degradado, caído), evidencia y siguiente acción.", "Separa lo observado de lo supuesto y no recomiendes reinicios sin una causa."),
 "gestion-de-tareas": ("Si piden un plan de proyecto con dependencias complejas.", "Lista de tareas con responsable, fecha y estado, en tabla.", "Comprueba que cada tarea tiene un resultado comprobable y que las fechas son coherentes."),
 "resumen-de-reunion": ("Si piden la transcripción literal o analizar el rendimiento de las personas.", "Decisiones, acciones con responsable y fecha, y temas abiertos.", "No añadas nada que no esté en las notas; comprueba nombres, cifras y fechas contra el original."),
 "especificacion-producto": ("Si ya hay una especificación aprobada y solo se pide implementarla.", "Problema, usuarios, requisitos, criterios de aceptación y fuera de alcance.", "Cada requisito debe poder probarse; marca las suposiciones que no se han confirmado."),
 "priorizacion": ("Si hay una sola opción o la decisión ya está tomada.", "Tabla de opciones con criterio, puntuación y la recomendación final.", "Comprueba que las puntuaciones salen de criterios dichos y que se explica el desempate."),
 "preparar-llamada": ("Si no hay información de la cuenta ni objetivo de la llamada.", "Objetivo, contexto de la cuenta, preguntas clave y posibles objeciones.", "No inventes datos de la cuenta; marca lo que falta por confirmar antes de la llamada."),
 "respuesta-a-cliente": ("Si es un mensaje interno o la cuenta tiene un asunto legal abierto.", "Respuesta lista para enviar: saludo, solución, siguientes pasos y cierre.", "Comprueba nombre, hechos y compromisos; no prometas plazos o importes que no te dieron."),
}


def main() -> None:
    hechas = 0
    for md in sorted(ROOT.glob("*/skills/*/SKILL.md")):
        if md.parts[-4] == "claude" or md.parent.name not in T:
            continue
        no, sal, ver = T[md.parent.name]
        raw = md.read_text(encoding="utf-8")
        if not re.search(r"^license:", raw, re.M):
            raw = raw.replace("\nmetadata:", "\nlicense: MIT\nmetadata:", 1)
        add = ""
        for head, txt in (("Cuándo no usarla", no), ("Formato de salida", sal), ("Verificación", ver)):
            if not re.search(rf"^##\s+{head}", raw, re.M):
                add += f"\n## {head}\n{txt}\n"
        md.write_text(raw.rstrip("\n") + "\n" + add, encoding="utf-8")
        hechas += 1
    print(hechas, "skills de plugins procesadas")


if __name__ == "__main__":
    main()
