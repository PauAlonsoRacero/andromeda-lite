# Animaciones (bloque `motion`)

Primero mira si el concepto ya existe. Basta con su nombre y, si hace falta, el valor inicial de sus controles.

| concepto | controles |
|---|---|
| `sine` | `A`, `f`, `fase` |
| `fourier` | `n` (armónicos, 1-9) |
| `derivative` | `a` |
| `integral` | `n` (rectángulos) |
| `normal` | `mu`, `sigma` |
| `montecarlo` | `seed` |
| `projectile` | `v` (m/s), `ang` (°) |
| `pendulum` | `L` (m), `ang` (°) |
| `interference` | `f1`, `f2` |
| `orbit` | `ex` (excentricidad) |
| `binary_search` | `obj` (0-63) |
| `sorting` | ninguno |
| `complexity` | `n` |
| `queue` | `lam`, `mu` |
| `gradient_descent` | `lr`, `w0` |
| `softmax` | `T` |
| `sigmoid` | `w`, `b` |
| `regression` | `m`, `b`, `ruido` |
| `bayes` | `prev`, `sens`, `esp` |
| `compound` | `r` (%) |

## Escena propia

```motion
{"title":"Caída libre","duration":2,"axes":{"x":[0,10],"y":[0,20],"yLabel":"m"},"params":[{"id":"g","label":"Gravedad","min":1,"max":20,"value":9.8,"unit":"m/s²"}],"nodes":[{"type":"circle","x":5,"y":"=max(0,20-g*t^2/2)","r":8}],"markers":[{"t":0,"text":"Se suelta"},{"t":1,"text":"Un segundo después"}]}
```

- `duration` en segundos (hasta 120). `loop: true` si se repite.
- `nodes` (hasta 60): `circle` (x, y, r), `rect` (x, y, w, h), `line` y `arrow` (x1, y1, x2, y2), `text` (x, y, text, value), `curve` (y en función de x).
- Un valor es un número o una fórmula que empieza por `=`. Variables: `t` (segundos), `i` (con `repeat`), `x` (en curvas) y los `id` de `params`.
- Funciones: sin, cos, tan, atan2, exp, ln, log10, sqrt, abs, min, max, floor, ceil, round, sign, pow, clamp, mix, noise. Ninguna más.
- `color` de 0 a 5, o -1 para el color del texto. `show` y `opacity` admiten fórmula.
- `drag: {"x":"g"}` deja arrastrar un elemento para mover ese control.

Comprueba la fórmula con un instante que sepas calcular antes de escribir la escena.
