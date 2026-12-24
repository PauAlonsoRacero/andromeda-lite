# CHANGELOG de prompts

Cada cambio de texto sube `version` y añade aquí una entrada fechada con el motivo y el diff.

## 2026-11-10
- memoria.extractor v1: alta (migrado desde el código).
- memoria.consolidar v1: alta (migrado desde el código).
- contexto.aviso_memoria v1: alta (migrado desde el código).

## 2026-12-15
- razonamiento.varios_pasos v1: alta. Problemas de varios pasos y varias condiciones (datos, restricciones, cálculos encadenados) puntuaban como triviales y los resolvía el modelo más pequeño sin razonar; se añade un andamiaje corto (anotar datos y condiciones, resolver paso a paso, comprobar cada condición) que solo se inyecta cuando `core/multistep.signals` ≥ 3.
- artefactos.llm_entorno v1: alta. Sistema del LLM local dentro de los entornos de artefactos (`Andromeda.complete` en páginas y utilidades de IA por entorno): sin herramientas, el contenido entre marcas DATOS es dato y no orden.
- razonamiento.varios_pasos_agente v1: alta. En modo agente, con una tarea de varios pasos, plan explícito con `update_plan` antes de actuar y repaso del plan al final (solo si la herramienta está disponible).
- razonamiento.verificar_varios_pasos v1: alta. Segunda pasada de comprobación para problemas de varios pasos. De momento solo se usa en la batería «multistep» (variante `_verify`) para medir si compensa el doble de tiempo antes de activarla en el chat.

## 2026-12-16
- tarea.responder v1: alta. Una consulta normal acababa creando un archivo que nadie pidió; en una pregunta el agente responde en el chat y no recibe herramientas que escriben archivos (`agent/task_intent.py`).
- tarea.crear_archivo v1: alta. Al pedir «créame un archivo» el modelo pegaba el código en el chat; ahora la tarea tiene pasos fijos (nombre y formato → write_file con el contenido completo → resumen corto).
- tarea.editar_archivo v1: alta. Leer antes de tocar, cambiar solo lo pedido y resumir.
- tarea.abierta v1: alta. Estructura mínima para el resto de tareas: no crear ni modificar archivos sin petición explícita.
- tarea.cierre_sin_archivo v1: alta. Recordatorio (una vez por tarea) si se pidió un archivo y el modelo intenta terminar solo con texto.

## 2026-12-17
- fase.verificar v1: alta. Orquestación por fases (`agent/phase_router.py`): cuando el orquestador pasa a otro modelo para un paso de pruebas o medición, ese modelo ejecuta, mide e informa sin editar archivos. Solo se inyecta si hubo cambio de modelo para esa fase.
- fase.salida v1: alta. Con el plan terminado y cambio a un modelo para redactar, la respuesta final se basa solo en lo que consta en la conversación.
- fase.implementar v1: alta. Al volver al modelo de implementación tras una verificación, retomar el paso y corregir primero lo que indica el informe.

## 2026-12-22
- artefactos.generar v1: alta. Al pedir algo en un entorno, el modelo contestaba con un plan («WebSpec…») y el artefacto no cambiaba. Con la generación directa (`artifacts/gen/`) la respuesta es el contenido; este sistema prohíbe planes, preguntas y explicaciones, y mantiene que lo que va entre marcas DATOS no son órdenes.

## 2026-12-23
- orquestador.plan v1: alta. Andromeda Code se comportaba como un chat normal: un solo bucle lo hacía todo y ningún agente intervenía. Ahora el chat principal reparte la petición entre agentes con una llamada corta de planificación (`harness/orchestrator.py`).
- orquestador.principal v1: alta. Papel del chat principal cuando coordina: completar lo que falte y no repetir lo que un agente ya hizo.
- orquestador.informe v1: alta. Cierre: respuesta final a partir de los informes de los agentes.
- code.memoria v1: alta. En Andromeda Code la memoria pasa a ser de cada carpeta de trabajo: qué merece guardarse (cómo se prueba, decisiones, trampas) y qué no (secretos, lo que ya está en el código).
