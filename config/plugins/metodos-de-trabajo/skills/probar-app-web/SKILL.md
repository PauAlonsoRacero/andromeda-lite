---
name: probar-app-web
description: "Prueba una aplicación web local en el navegador con Playwright: arrancar el servidor, abrir la página, interactuar como lo haría una persona, comprobar resultados, capturas y errores de consola, y dejar la prueba escrita. Úsala cuando pidan probar una web local, comprobar que un formulario o flujo funciona en el navegador o depurar un fallo de interfaz."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file find_files write_file run_command command_output command_stop"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Probar una app web"
  andromeda-triggers: "probar la web probar en el navegador playwright test e2e prueba de extremo a extremo formulario no funciona botón no hace nada captura de pantalla consola del navegador localhost webapp testing browser test end to end"
  andromeda-modes: "code"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: texto escrito para Andromeda (licencia del proyecto)"
  andromeda-inspiration: "anthropics/skills, skills/webapp-testing (Apache-2.0, Anthropic): pruebas de aplicaciones web locales con Playwright; texto propio"
---
Solo contra servidores locales (localhost) de la persona; nada de webs ajenas.

1. **Cómo se arranca**: busca el comando en los scripts del proyecto (`find_files`, `read_file`) y la URL local. Si ya está arrancado, úsalo.
2. **Playwright**: comprueba si el proyecto ya lo tiene. Instalarlo necesita red y permiso: pregúntalo antes.
3. **Arranca el servidor** en segundo plano con `run_command` (con permiso) y espera a que responda leyendo su salida con `command_output`.
4. **Reconoce antes de actuar**: abre la página, espera a que termine de cargar, haz una captura y lista los elementos con los que vas a interactuar. Usa selectores por papel y texto visible, no clases generadas.
5. **Escribe la prueba** con `write_file` en la carpeta de tests del proyecto: pasos como los haría una persona (rellenar, pulsar, esperar) y comprobaciones del resultado visible, no de detalles internos.
6. **Ejecuta y recoge**: resultado, capturas y errores de la consola del navegador. Si falla, separa fallo de la app de fallo de la prueba (selector, espera).
7. **Para el servidor** con `command_stop` al terminar.

## Ejemplo
«El formulario de contacto no envía»: servidor en localhost:5173; captura; el botón está deshabilitado porque el campo teléfono es obligatorio pero no se ve; prueba que rellena los tres campos y espera «Mensaje enviado»; error de consola 422 → fallo de la app.

## Versión compacta
Arranca el servidor local y espera a que responda. Abre la página, espera a que cargue y haz una captura. Escribe una prueba que haga lo que haría una persona y compruebe lo que se ve. Ejecuta, revisa la consola y para el servidor.

## Ampliación
- Prueba en dos tamaños (escritorio y móvil) cuando el fallo pueda ser de diseño adaptable.
- Evita esperas fijas; espera a un texto o a que termine la red.
- Guarda la traza de Playwright solo cuando haya que depurar un fallo, no en cada ejecución.

## Cuándo no usarla
Para auditar accesibilidad o rendimiento de una web ya hecha (revision-web) o para tests unitarios sin navegador (test-writing).

## Formato de salida
Pasos seguidos, resultado de la prueba, capturas y errores de consola, y la ruta de la prueba guardada.

## Verificación
La prueba falla si se rompe el flujo que comprueba, no usa esperas fijas y el servidor queda parado al final.
