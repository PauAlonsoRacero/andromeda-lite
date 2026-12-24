# Revisión de cambios con persistencia

1. Sigue un consumidor real desde la acción hasta el valor persistido. Compara el flujo anterior y el nuevo bajo la misma entrada.
2. Si cambia un valor predeterminado, distingue omitido, nulo, vacío, cero y falso. Comprueba cómo los serializa el cliente.
3. Señala primero pérdidas de datos o roturas reproducibles. Una sospecha que necesita contexto va en preguntas abiertas. No inventes números de línea.
4. Da un contraejemplo mínimo y una aserción que habría detectado el fallo. Si falta el diff, pide su ubicación. Si no hay hallazgos, declara el alcance y las pruebas pendientes.
