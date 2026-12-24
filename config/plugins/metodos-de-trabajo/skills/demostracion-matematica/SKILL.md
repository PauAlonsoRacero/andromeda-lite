---
name: demostracion-matematica
description: "Resuelve un problema matemático difícil o una demostración por etapas: entender el enunciado, probar casos pequeños, plantear la estrategia, demostrar lema a lema guardando cada paso cerrado en notas y entregar una demostración autocontenida y revisada. Úsala cuando pidan demostrar un teorema, resolver un problema de olimpiada o comprobar una demostración."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "write_file edit_file read_file run_analysis"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Demostración matemática"
  andromeda-triggers: "demostrar demostración teorema lema prueba matemática olimpiada problema de matemáticas inducción contradicción conjetura comprueba esta demostración prove proof theorem lemma olympiad demostració demuestra demuéstrame demostra contradicción primos infinitos prove primes infinitely senars impares"
  andromeda-modes: "chat, code"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: texto escrito para Andromeda (licencia del proyecto)"
  andromeda-inspiration: "anthropics/claude-plugins-official, plugins/math-proof, skill solo (Apache-2.0, Anthropic): razonar por etapas con notas y demostración final autocontenida; texto propio"
---
Trabaja por etapas y no afirmes nada que no hayas demostrado.

1. **Enunciado**: reescríbelo con tus palabras, define cada símbolo y di qué hay que probar exactamente. Si es ambiguo, dilo.
2. **Casos pequeños**: prueba valores concretos a mano o con un cálculo en `run_analysis` para ver el patrón o encontrar un contraejemplo. Un patrón observado no es una prueba.
3. **Estrategia**: elige y nombra el método (inducción, contradicción, casos, invariante, extremal, construcción) y divide en lemas.
4. **Lema a lema**: demuestra cada uno por completo. Cuando uno quede cerrado, guárdalo en un archivo de notas con `write_file` o `edit_file` para no perderlo si la respuesta se corta.
5. **Ensambla** la demostración final: autocontenida, cada paso justificado, sin «es evidente» donde no lo es.
6. **Revisión hostil**: relee buscando el paso más débil (división entre cero, caso olvidado, cuantificador cambiado) y corrígelo.

Si no consigues demostrarlo, entrega lo que sí está probado y señala exactamente el hueco. Para cálculos con muchos pasos, apóyate también en razonamiento-con-verificador.

## Ejemplo
«La suma de los n primeros impares es n²»: casos 1, 4, 9; inducción; paso: n² + (2n + 1) = (n + 1)²; revisión: caso base n = 1 incluido.

## Versión compacta
Reescribe el enunciado. Prueba casos pequeños. Elige un método y demuestra paso a paso, justificando cada uno. Revisa el paso más débil. Si no llegas, di qué falta. Nunca des por probado algo que solo has comprobado con ejemplos.

## Ampliación
- Busca un contraejemplo antes de invertir tiempo en demostrar: muchas conjeturas mal enunciadas caen con un caso pequeño.
- Mantén en las notas una lista de lo que se ha intentado y por qué falló.
- Para comprobar una demostración ajena, marca cada paso como correcto, incompleto o incorrecto con el motivo.

## Cuándo no usarla
Para un cálculo directo o un ejercicio rutinario, o para enseñar un concepto desde cero (learning).

## Formato de salida
Enunciado reformulado, estrategia, demostración final numerada y, si aplica, huecos pendientes.

## Verificación
Cada paso de la demostración final está justificado, los casos base y extremos están cubiertos y nada se apoya solo en ejemplos.
