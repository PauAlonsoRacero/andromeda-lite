# Técnicas de arte generativo (canvas)

## Campo de flujo
Rejilla de ángulos θ = ruido(x·escala, y·escala)·2π·vueltas. Muchas partículas avanzan siguiendo el ángulo de su celda y dejan rastro con alfa baja (0,02–0,1). Parámetros: escala del ruido, vueltas, nº de partículas, longitud del trazo. Expresa: corrientes, viento, vetas.

## Sistemas de partículas con fuerzas
Cada partícula tiene posición, velocidad y masa. Fuerzas: atracción a puntos, repulsión entre vecinas (radio corto), fricción. Integra con paso fijo. Expresa: enjambres, gravedad, cardúmenes.

## Subdivisión recursiva
Divide un rectángulo en dos con un corte aleatorio; repite hasta una profundidad o un tamaño mínimo; colorea por profundidad. Expresa: arquitectura, mosaicos, orden y azar.

## Crecimiento por agregación (DLA)
Partículas en paseo aleatorio se pegan al tocar el racimo. Lento: limita a 2.000–5.000 partículas y usa una rejilla para vecinos. Expresa: corales, escarcha, ramificaciones.

## Líneas desplazadas
Líneas horizontales cuyos puntos se desplazan en vertical por ruido; superpuestas con transparencia. Expresa: estratos, paisajes, sonido.

## Teselado de Voronoi aproximado
Puntos semilla; cada píxel (o celda de una rejilla gruesa) toma el color del punto más cercano. Para que sea rápido, trabaja a 1/4 de resolución y escala. Expresa: células, piedra, mapas.

## Combinar técnicas
- Como mucho dos: una para la estructura (subdivisión, Voronoi) y otra para la textura (flujo, líneas).
- El color expresa la filosofía: define la paleta antes del algoritmo.

## Calidad
- Evita el «ruido sin intención»: cada parámetro debe cambiar algo visible.
- Revisa 10 semillas seguidas: si más de 3 salen vacías o saturadas, ajusta los rangos.
- Composición: deja zonas de respiro; un 20–40 % del lienzo con poca densidad suele mejorar la pieza.
