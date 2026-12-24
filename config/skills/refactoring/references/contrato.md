# Extracción de una transición de estados

1. Documenta qué se devuelve, qué se escribe y en qué orden. Incluye errores y llamadas repetidas. Guarda el comportamiento actual incluso si parece extraño.
2. Separa la decisión pura del adaptador que escribe o emite eventos. Mantén la transacción y su límite de confirmación en el adaptador.
3. Prueba el cambio con entradas clonadas. Compara valores, excepciones, argumentos y número de efectos. Una igualdad del estado final puede ocultar un cobro duplicado.
4. Si cambia un contrato, separa esa corrección y consulta el comportamiento deseado. Retira el puente antiguo solo cuando todos los consumidores usen la nueva función.
