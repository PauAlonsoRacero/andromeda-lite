# VIS-03 · Escala tipográfica y de espaciado

Generado por `scripts/design/type_scale.py` (no editar a mano).

## Escala (tokens en `styles/index.css`, bloque «ESCALA TIPOGRÁFICA Y DE ESPACIADO»)

| Familia | Tokens |
|---|---|
| Tamaño | `--fs-micro` 10.5px · `--fs-xs` 11.5px · `--fs-sm` 12.5px · `--fs-base` 13.5px · `--fs-md` 15px · `--fs-lg` 18px · `--fs-xl` 24px |
| Interlineado | `--lh-tight` 1.25 · `--lh-snug` 1.45 · `--lh-body` 1.6 |
| Peso | `--fw-regular` 400 · `--fw-medium` 500 · `--fw-semibold` 600 · `--fw-strong` 650 · `--fw-bold` 700 |
| Espacio | `--sp-1` 4px · `--sp-2` 8px · `--sp-3` 12px · `--sp-4` 16px · `--sp-5` 20px · `--sp-6` 24px · `--sp-8` 32px · `--sp-10` 40px |

## Inventario

| Propiedad | Usos con token | Literales restantes | Literales que coinciden con la escala | Fuera de escala (valor: usos) |
|---|---|---|---|---|
| font-size | 982 | 292 | 0 | 13px: 95, 12px: 62, 14px: 44, 11px: 28, 17px: 10, 10px: 9, 16px: 8, 22px: 7, 20px: 7, 26px: 7, 9px: 3, 28px: 2 |
| line-height | 37 | 91 | 0 | 1.5: 34, 1.55: 22, 1: 9, 1.4: 5, 1.3: 5, 1.15: 5, 1.65: 3, 1.35: 3, 1.2: 2, 20px: 1, 12px: 1, 1.7: 1 |
| font-weight | 340 | 23 | 0 | 550: 16, 800: 3, 450: 3, 620: 1 |

Los literales **fuera de escala** son reglas de 1.0/1.1: pasarlos al token más cercano cambiaría su aspecto, y VIS-03 lo prohíbe. Quedan registrados aquí. El código nuevo usa tokens y la regla de abajo impide añadir más.

## Regla: estilos en línea

`--check` cuenta tamaños, pesos, interlineados y espacios literales en `style=` de los .jsx; el tope por archivo está en `tests/manifests/estilos_inline.json` y solo puede bajar. Total actual: **447** en 35 archivos.
