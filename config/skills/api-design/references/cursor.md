# Paginación estable

1. Ordena por una pareja única, por ejemplo fecha e identificador ascendentes. Compara la pareja completa con el último elemento entregado.
2. Lee un elemento extra para saber si hay continuación. Genera el cursor desde el último devuelto. En el último lote devuelve next=null.
3. Mantén los filtros entre páginas. Documenta la respuesta ante un cursor incompatible y el máximo de elementos por petición.
4. Repite con fechas idénticas y una inserción anterior al cursor. Si hace falta reconstruir una instantánea exacta, especifica su versión y duración. Un cursor por sí solo no la garantiza.
