# Señales de que un cambio rebaja el listón

Búscalas en el diff de cada cambio. Si aparece una, para y pregunta.

## Supresiones nuevas
- Python: «# noqa», «# type: ignore», «# pragma: no cover», «# nosec».
- JavaScript/TypeScript: «eslint-disable», «@ts-ignore», «@ts-expect-error» sin explicación, «// prettier-ignore» masivo.
- Otros: «#[allow(...)]» en Rust, «//nolint» en Go, «@SuppressWarnings» en Java.

## Tests debilitados
- Tests marcados como saltados o esperados a fallar (skip, xfail, it.skip, xit, @Disabled).
- Tests borrados o archivos de test eliminados.
- Aserciones quitadas o cambiadas por otras triviales (assert True, expect(x).toBeDefined()).
- Valores esperados ajustados al resultado actual sin explicar por qué el anterior era incorrecto.
- Tiempos de espera o tolerancias ampliados para que pase.

## Código a medio hacer
- «raise NotImplementedError», «throw new Error("Not implemented")», «TODO» en código nuevo de producción.
- Bloques de excepción vacíos o que solo registran y siguen.

## Configuración rebajada
- Umbral de cobertura reducido, reglas del linter desactivadas, exclusiones nuevas en la configuración de tests o de análisis.
- Cambios en el propio archivo de calidad.

## Excusas habituales (y respuesta)
- «Es un test inestable» → se marca como inestable con issue y fecha, no se borra.
- «El linter se equivoca aquí» → la supresión lleva el motivo y la regla concreta, nunca genérica.
- «Lo arreglo luego» → ticket ahora, con fecha; si no, no entra.
