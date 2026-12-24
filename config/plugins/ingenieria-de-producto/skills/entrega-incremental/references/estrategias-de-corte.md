# Estrategias de corte

## Vertical (preferida)
Un camino completo por todas las capas en cada corte:
1. Crear una tarea (datos + API + interfaz mínima) → tests en verde, se puede crear desde la interfaz.
2. Listar tareas → se ven.
3. Editar una tarea → se modifica.
4. Borrar con confirmación → ciclo completo.
Cada corte entrega algo que funciona de punta a punta.

## Contrato primero
Cuando dos partes avanzan a la vez:
0. Define el contrato (tipos, interfaces, esquema de la API).
1a. Implementa el servidor contra el contrato con sus tests.
1b. Implementa la interfaz contra datos de ejemplo que cumplen el contrato.
2. Integra y prueba de punta a punta.

## Riesgo primero
Lo más incierto, antes:
1. Demuestra que la conexión en tiempo real funciona (lo más arriesgado).
2. Construye las actualizaciones sobre esa conexión.
3. Añade reconexión y modo sin conexión.
Si el 1 falla, lo sabes antes de invertir en el 2 y el 3.

## Interruptores (feature flags)
- Para cambios que no pueden verse a medias: el código nuevo entra apagado y se enciende al final.
- Un interruptor por funcionalidad, con nombre claro y valor por defecto apagado.
- Tests con el interruptor encendido y apagado.
- Al terminar y comprobar, se elimina el interruptor y el camino viejo (es deuda si se queda).

## Señales de que el corte es malo
- Necesitas tocar más de 5–6 archivos en un solo incremento.
- Los tests no pueden decir si el incremento funciona.
- El incremento solo tiene sentido cuando llegue el siguiente (corte horizontal).

## Simplicidad
✗ Un bus de eventos genérico con middleware para una notificación → ✓ una llamada a función.
✗ Una fábrica abstracta para dos componentes parecidos → ✓ dos componentes con utilidades compartidas.
✗ Un generador de formularios por configuración para tres formularios → ✓ tres formularios.
