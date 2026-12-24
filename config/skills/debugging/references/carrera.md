# Fallos al cambiar de contexto

1. Usa dos identificadores estables y un transporte controlado con promesas pendientes. Captura los identificadores al enviar. Guarda solo identificadores sintéticos y tiempos relativos.
2. Fuerza la secuencia del caso. Comprueba en cada evento el historial persistido, la vista seleccionada y el indicador de actividad por separado.
3. Si el historial es correcto pero la vista falla, inspecciona el selector y su suscripción. Si ambos fallan, rastrea la clave utilizada al confirmar la escritura.
4. Si el error desaparece al quitar la red, mantén los retardos y sustituye únicamente el contenido. Un temporizador fijo oculta la carrera.
5. Regresión adicional: cancela A después de empezar B. B debe seguir activo hasta su propia respuesta.
