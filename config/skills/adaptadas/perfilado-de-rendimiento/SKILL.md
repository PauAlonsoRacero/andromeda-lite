---
name: perfilado-de-rendimiento
description: "Mide antes de optimizar: perfila CPU y memoria de código Python, Node.js o Go (cProfile, py-spy, tracemalloc, --cpu-prof, pprof), localiza el cuello de botella real y compara antes y después con la misma carga. Úsala cuando un programa vaya lento, gaste demasiada CPU o memoria, haya una fuga de memoria o pidan perfilar código."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "run_command read_file read_symbol search_files edit_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Perfilado de rendimiento"
  andromeda-triggers: "perfilar perfilado profiling profiler cprofile py-spy tracemalloc flamegraph flame graph fuga de memoria memory leak cuello de botella bottleneck consumo de cpu consumo de memoria programa lento script lento va muy lento benchmark pprof perfilar codi"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/skills/performance-profiler"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Regla: sin medición no hay optimización. Un cambio cada vez.

1. **Reproduce** con una entrada fija y mide la línea base con `run_command` (mediana de 5 ejecuciones): `python -m timeit`, `/usr/bin/time -v` en Linux o `time` en macOS.
2. **Perfila**:
   - Python CPU: `python -m cProfile -s cumtime script.py | head -40` (o `py-spy record -o perfil.svg -- python script.py` si está instalado).
   - Python memoria: `tracemalloc` con `snapshot.statistics("lineno")[:10]`.
   - Node.js: `node --cpu-prof app.js` y `node --heap-prof app.js`. Go: `go test -cpuprofile cpu.out` y `go tool pprof -top cpu.out`.
3. **Top 3** funciones por tiempo acumulado; lee su código con `read_symbol`.
4. **Hipótesis** frecuentes: consultas N+1 (pasa a sql-optimization), bucles cuadráticos, E/S síncrona dentro de un bucle, objetos caros recreados, regex compiladas en cada vuelta, cargar todo en memoria en lugar de iterar.
5. **Cambia una cosa** (`edit_file`), vuelve a medir igual y conserva el cambio solo si mejora fuera del ruido (> 5 %).

## Ejemplo
| Paso | Mediana | Nota |
|---|---|---|
| Base | 8,4 s | `cProfile`: 71 % en `normalizar()` |
| `re.compile` fuera del bucle | 2,9 s | −65 %, misma salida verificada |

## Cuándo no usarla
Si lo lento es una consulta SQL concreta (sql-optimization), una página web (revisión web) o el fallo es un error y no la velocidad (debugging).

## Formato de salida
Comando de medida, tabla paso | mediana | nota, el cuello de botella con archivo:función y el cambio propuesto.

## Verificación
Hay medida antes y después con el mismo comando y la misma entrada; la salida del programa no cambió.
