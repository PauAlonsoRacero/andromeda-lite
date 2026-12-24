# SEC-12 — Barreras de seguridad para terminal, navegador y archivos

Plan Maestro v10. Pruebas en `tests/test_v10_sec12_barreras.py`: una prueba nombrada por barrera.

Las barreras de superficies que aún no existen están marcadas `xfail(strict=True, raises=AssertionError)`:

- Fallan solo con «superficie inexistente», así que la marca no tapa otro error de la prueba.
- Cuando PANE-02/03/04 construyan la superficie, el XPASS rompe la batería y obliga a quitar la marca y comprobar la barrera de verdad.

| ID | Barrera | Estado | Tarea que la exige |
|---|---|---|---|
| B-ENV-1 | El entorno de los procesos hijos es una lista blanca: ni el token de sesión ni las claves entran | Pasa | PANE-02 |
| B-FILES-1 | Un enlace simbólico que sale del proyecto no se sigue (G-056) | Pasa | PANE-04 |
| B-FILES-2 | `/api/files/read`, `/raw` y `/preview` no salen de la carpeta (`..`, absolutas, `~`, `C:/`) (G-025) | Pasa | PANE-04 |
| B-FILES-3 | `/api/files/view/…` no sale de la carpeta | Pasa | PANE-04 |
| B-FILES-4 | El modelo no puede escribir la configuración de seguridad (`mcp_servers.yaml`, `security.json`, `ANDROMEDA_ALLOW_SHELL`) | Pasa | PANE-04 |
| B-OPEN-1 | Abrir enlaces: solo `http`/`https`, tope de longitud, sin shell | Pasa | PANE-04 |
| B-WS-1 | El WebSocket de la terminal rechaza un `Origin` ajeno | Pasa (PANE) | PANE-02 |
| B-WS-2 | El WebSocket rechaza un `Host` ajeno (DNS rebinding) | Pasa (PANE) | PANE-02 |
| B-WS-3 | El token no viaja en la URL del WebSocket | Pasa (PANE) | PANE-02 |
| B-PTY-1 | El PTY usa el entorno de lista blanca | Pasa (PANE) | PANE-02 |
| B-BROWSER-1 | El navegador bloquea la IP y los puertos de Andromeda, las redes privadas y los metadatos de nube | Pasa (PANE) | PANE-03 |
| B-BROWSER-2 | Perfil sin cookies de Andromeda; descargas y permisos denegados | Pasa (PANE) | PANE-03 |
| B-OPEN-2 | «Abrir en…» (editor externo) sin shell y con la ruta validada | Pasa (PANE) | PANE-04 |

Nombres que fijan las pruebas para las superficies futuras. Si una tarea elige otros, actualiza la prueba en la misma entrega:

- WebSocket: `/api/code/terminal/ws`
- PTY: `app.code.pty`
- Navegador: `app.browser.policy`, con `allowed(url)` y `profile()`
- «Abrir en…»: `/api/files/open-in`
