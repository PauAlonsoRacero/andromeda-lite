---
name: verificar-antes-de-terminar
description: "Exige evidencia reciente antes de afirmar que algo está hecho, arreglado o en verde: identificar el comando que lo prueba, ejecutarlo completo, leer la salida y solo entonces informar con el resultado. Úsala antes de dar por terminada una tarea de código, decir que los tests pasan o que un fallo está corregido."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "run_command read_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Verificar antes de terminar"
  andromeda-triggers: "dar por terminado antes de terminar está terminado tests pasan pasan los tests todo en verde evidencia bug definición de hecho definition of done before done claim done all tests pass abans d'acabar tot en verd"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "obra/superpowers"
  upstream-path: "skills/verification-before-completion"
  upstream-commit: "22f0b463e7a5e579904dd6211a520321035526f7"
  upstream-license: "MIT"
  upstream-author: "Jesse Vincent"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Sin evidencia de este turno no hay afirmación de éxito.

1. **Identifica** la afirmación y el comando que la demuestra:
   | Afirmación | Evidencia necesaria | No basta |
   |---|---|---|
   | Los tests pasan | salida del test con 0 fallos | una ejecución anterior, «debería» |
   | El lint está limpio | salida del linter con 0 errores | que compile |
   | Compila o empaqueta | código de salida 0 del build | que el lint pase |
   | El bug está arreglado | el síntoma original ya no aparece | haber cambiado el código |
   | Un subagente terminó | el diff o los archivos cambiados | su informe de éxito |
2. **Ejecuta** el comando COMPLETO con `run_command` ahora (no un subconjunto).
3. **Lee** el código de salida y el recuento de fallos, avisos y omitidos.
4. **Informa** con la evidencia: «`pytest -q` → 48 passed, 0 failed». Si falla, di el estado real y el primer error.
Señales de alarma: «debería funcionar», «probablemente», «parece», celebrar antes de ejecutar, fiarse de un informe sin ver el diff.

## Ejemplo
Mal: «Listo, ya funciona.»
Bien: «`pytest tests/test_pagos.py -q` → 12 passed; `ruff check .` → All checks passed. El caso del bug (`importe=0`) devuelve 0.»

## Cuándo no usarla
Si la tarea no tiene nada ejecutable que comprobar (texto, ideas) o piden revisar un razonamiento matemático (razonamiento-con-verificador).

## Formato de salida
Lista afirmación → comando → resultado literal resumido; al final, el estado global (hecho o no hecho).

## Verificación
Cada afirmación de éxito va acompañada del comando ejecutado en este turno y de su resultado.
