# Plantilla de ticket

```md
# NN: Título del ticket

**Qué se construye:** el comportamiento de punta a punta que este ticket hace funcionar, visto por quien lo usa; no una lista por capas.

**Bloqueado por:** números y títulos de los tickets que deben acabar antes, o «Ninguno (se puede empezar ya)».

**Estado:** listo

- [ ] Criterio de aceptación 1 (comprobable por sí solo)
- [ ] Criterio de aceptación 2
```

## Reglas de corte vertical
- Camino estrecho pero COMPLETO por todas las capas.
- Demostrable o verificable por sí solo.
- Cabe en una sesión con contexto limpio (si no, pártelo).
- El prefactor va primero y sin cambiar comportamiento.

## Criterios de aceptación
- Bien: «Al exportar la factura 2026-0012 se descarga un CSV con 5 columnas y la fila de total».
- Mal: «La exportación funciona bien».

## Cambios masivos: expandir–migrar–contraer
Un cambio mecánico con mucho alcance (renombrar algo usado en cientos de sitios) rompe todo a la vez y ningún corte vertical queda en verde. Se secuencia así:
1. **Expandir**: añade la forma nueva junto a la vieja; todo sigue funcionando.
2. **Migrar**: mueve los usos por lotes (cada lote, un ticket), en verde tras cada uno.
3. **Contraer**: quita la forma vieja cuando ya no la usa nadie.

## En un gestor de incidencias
Publica en orden de dependencias (bloqueadores primero) para poder citar identificadores reales. Usa la relación de bloqueo nativa si la tiene; si no, «Bloqueado por: #12». Si venía de una incidencia madre, enlaza cada ticket como hija y no cierres ni modifiques la madre.
