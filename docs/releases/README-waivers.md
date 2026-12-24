# Exenciones de la puerta de lanzamiento (`waivers.json`)

La puerta de lanzamiento (`scripts/release_gate.py`, ver [docs/dev/rel02-puerta.md](../dev/rel02-puerta.md)) bloquea la release si una condición no pasa. Una condición que **no se puede cumplir todavía por falta de un recurso externo** (certificados de firma, un Ollama real) se puede **eximir de forma explícita y auditable** en `docs/releases/waivers.json`. No existe ninguna variable de entorno ni opción de la línea de órdenes que haga lo mismo.

## Qué lleva cada exención (todos los campos son obligatorios salvo el último)

| Campo | Contenido |
|---|---|
| `id` | Identificador único, p. ej. `W-1.2.0-firmados` |
| `check` | Chequeo que se exime: `firmados`, `ollama`, `os`, `suites`, `dependencias`, `visual`, `presupuestos`, `documentacion` (nunca `seguridad` ni `regresiones`) |
| `version` | Versión exacta a la que se aplica (`1.2.0`); en otra versión no vale |
| `reason` | Motivo escrito (mínimo 20 caracteres): qué falta y qué se hace mientras tanto |
| `owner` | Responsable de retirarla (`mantenedor`) |
| `created` | Fecha de alta, `AAAA-MM-DD` |
| `expires` | Fecha de caducidad, `AAAA-MM-DD`; posterior a `created` y como mucho 180 días después |
| `removal_condition` | Qué tiene que ocurrir para retirarla |
| `expires_at_version` | (opcional) versión desde la cual ya no vale, p. ej. `1.3.0` |

## Qué hace la puerta con ellas
- Una exención **incompleta, sin motivo o responsable, caducada, de otra versión, sobre un chequeo desconocido o no eximible, o repetida NO se aplica**: la puerta lo escribe como aviso (`⚠ exención «…» NO se aplica: …`) y la condición sigue fallando.
- Una exención válida convierte el estado en `waived`. La salida y `release-gate-report.json` guardan el resultado **real** del chequeo, el responsable, la caducidad y la condición de retirada, y las **notas de la release** incluyen la sección «Condiciones de lanzamiento no cumplidas del todo».
- Si el chequeo ya pasa, la exención se marca como innecesaria («retírala»). Si caduca en menos de 30 días, avisa.
- Validar el archivo sin lanzar nada: `python scripts/release_gate.py --verify-waivers` (código 1 si alguna entrada no vale). Una prueba (`tests/test_v10_rel02_puerta.py`) exige que el archivo del repositorio sea válido para la versión de `VERSION`.

## Exenciones de la 1.2.0 (primera release)
| Id | Chequeo | Por qué | Caduca | Se retira cuando |
|---|---|---|---|---|
| `W-1.2.0-firmados` | `firmados` | Sin certificados de Windows ni de Apple y sin clave de firma de `SHA256SUMS` creada | 2027-03-31 o versión 1.3.0 | Existen los secretos de firma ([checklist](CHECKLIST-primera-release.md)) y una release pasa el chequeo sin exención |
| `W-1.2.0-ollama` | `ollama` | La evaluación con modelos reales necesita un Ollama real; el runner no lo tiene | 2027-03-31 o versión 1.3.0 | La puerta puede ejecutar o recibir evidencia con modelos reales |

Responsable de ambas: `mantenedor`. **No se renuevan**: la 1.3.0 ya no las admite (`expires_at_version`), así que hay que resolver las condiciones o escribir exenciones nuevas, con su motivo, para esa versión.

## Procedimiento
1. **Añadir** (solo si de verdad no se puede cumplir): una entrada nueva con todos los campos; `python scripts/release_gate.py --verify-waivers`; commit del archivo **antes** de etiquetar. La revisión de la exención es parte de la revisión de la release.
2. **Renovar**: no se edita la fecha de la anterior; se escribe otra con `id` nuevo, motivo actualizado y `created` de hoy (siempre ≤ 180 días).
3. **Retirar**: cuando se cumpla la condición, se borra la entrada en el mismo commit que deja pasar el chequeo, y se anota en `CHANGELOG.md`.
4. **Tras publicar**: comprobar que las notas de la release listan lo exento. Lo que no está firmado se dice también en el aviso de las notas y en la app (`unsigned`).
