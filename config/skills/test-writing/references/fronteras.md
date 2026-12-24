# Pruebas de límites y caducidad

1. Escribe la unidad de tiempo y la convención del intervalo. Si no conoces el resultado en el instante exacto, explicita el supuesto antes de codificarlo.
2. Inyecta un reloj fijo. Usa el menor incremento que el almacenamiento pueda conservar. Evita esperas reales y orden implícito entre pruebas.
3. Comprueba la respuesta pública y los efectos que se prohíben al caducar. Restablece el reloj incluso si falla la aserción.
4. Comprueba que cambiar < por <= rompe el caso frontera en una copia aislada. Si no se puede ejecutar, documenta qué resultado esperas y el comando aplicable al proyecto.
