---
name: tdd-rojo-verde
description: "Desarrollo guiado por tests y prueba rojo-verde de un bug: primero un test que falla por el motivo correcto, después el cambio mínimo que lo pasa, refactorizar y comprobar que el test vuelve a fallar si se quita el arreglo. Úsala cuando pidan TDD, test primero, red-green-refactor o demostrar con un test que un bug está arreglado."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file search_files write_file edit_file run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "TDD rojo-verde"
  andromeda-triggers: "tdd test-driven development test primero tests primero test-first rojo verde red green red-green refactor test que falla demostrar el bug reproducir el bug con un test test-driven desenvolupament guiat per proves primer el test"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering-team/skills/tdd-guide; engineering-team/skills/red-green-proof"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani; RooAGI (red-green-proof, MIT)"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Ciclo corto. Ejecuta los tests con `run_command` en cada paso; no supongas resultados.

1. **Comportamiento**: una frase y un caso concreto (entrada → salida esperada).
2. **Rojo**: escribe UN test con `write_file` o `edit_file` y ejecútalo solo (`pytest -q tests/test_x.py::test_caso`, `npx vitest run archivo`). Debe fallar por la aserción, no por `ImportError` o `SyntaxError`.
3. **Verde**: el cambio mínimo en el código para que pase. Vuelve a ejecutar ese test.
4. **Refactor**: limpia con el test en verde y ejecuta la suite del módulo.

Para un bug (prueba rojo-verde):
1. Verifica la causa leyendo el código (`read_file`, `search_files`); no la deduzcas del nombre de la función.
2. Test que reproduce el fallo → rojo.
3. Arreglo → verde.
4. Quita el arreglo temporalmente y confirma que el test vuelve a rojo; restáuralo. Si no vuelve a rojo, el test no prueba el bug.
5. Suite completa.
Si no consigues un rojo real, dilo y no presentes el test como prueba.

## Ejemplo
Bug: `precio_final(100, descuento=0)` devuelve `None`.
```python
def test_descuento_cero_devuelve_precio():
    assert precio_final(100, descuento=0) == 100
```
Rojo: `assert None == 100` → arreglo `if descuento is None` en lugar de `if not descuento` → verde → sin el arreglo vuelve a rojo.

## Cuándo no usarla
Si solo piden añadir tests a código que ya funciona (test-writing) o depurar sin escribir tests (debugging).

## Formato de salida
Por paso: comando ejecutado, resultado (rojo o verde, con el mensaje de fallo resumido) y el cambio hecho.

## Verificación
Hay una ejecución en rojo y otra en verde del mismo test; en bugs, también el rojo al quitar el arreglo.
