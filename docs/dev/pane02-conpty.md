# PANE-02 fase 2 — terminal interactivo en Windows (ConPTY)

> Nota de numeración: el Plan Maestro v10 llama PANE-03 al *navegador integrado*; el terminal (PTY) es PANE-02 y su pendiente era
> «Windows ConPTY». Esto completa ese pendiente. El navegador controlado (fase 2 de PANE-03) NO se toca aquí.

## Qué hay
- `backend/app/code/pty.py` separa `Terminal` (anillo de recarga, contrapresión, tope de entrada, redimensionado acotado) de la
  plataforma, mediante el contrato `PtyBackend` (`read(timeout)`, `write`, `resize`, `alive`, `returncode`, `has_children`, `close`).
  - `PosixBackend`: `pty` de la biblioteca estándar, grupo de procesos propio, `SIGHUP`→`SIGKILL` al cerrar (igual que antes).
  - `ConPtyBackend`: `pywinpty` (`winpty.PtyProcess`), cierre con `terminate(force)` + `close(force)` y, si queda algo,
    `taskkill /PID <n> /T /F` (árbol).
- `pywinpty` es un **extra opcional** (`backend/requirements-extras.txt`, `pywinpty~=3.1; sys_platform == "win32"`, MIT). Se importa de
  forma perezosa (`_load_winpty`) y se detecta en ejecución: si falta, `GET /api/code/terminals` devuelve `supported:false`,
  `backend:"conpty"`, `reason:"winpty_missing"`, el icono del terminal no aparece y el panel explica cómo instalarlo; crear un terminal
  devuelve 409 con el mismo motivo. El resto de Andromeda funciona igual. No hay dependencia obligatoria nueva.
- Entorno mínimo: `child_env()` = lista blanca (`build_child_env`); en Windows se añaden solo `USERPROFILE, TEMP, TMP, SYSTEMROOT,
  SYSTEMDRIVE, WINDIR, COMSPEC, PATHEXT, APPDATA, LOCALAPPDATA, PROGRAMDATA, PROGRAMFILES(X86), HOMEDRIVE, HOMEPATH`. Nunca `os.environ`
  completo, ni el token de sesión, ni claves (la pasarela de `envutil` también aplica las variables marcadas `deny`).
- Shell en Windows: `COMSPEC` si es una ruta absoluta existente; si no, `%SYSTEMROOT%\System32\cmd.exe`.
- Límites: lectura ≤ `CHUNK` (16 KiB) por mensaje (en ConPTY se piden `CHUNK/4` caracteres: ≤ 16 KiB en UTF-8), anillo de recarga 256 KiB,
  entrada ≤ 64 KiB por escritura, tamaño 2–500 columnas × 2–200 filas (se acota también al crear), tope de 8 terminales, cola con
  contrapresión (256 mensajes), cierre por inactividad a los 30 min sin cliente.
- `has_children` usa `psutil` (ya dependencia obligatoria) en las dos plataformas (antes `ps --ppid`, solo Linux).

## Pruebas
`tests/test_v10_pane_conpty.py` inyecta un `pywinpty` FALSO (`_load_winpty` + `_is_windows`) y comprueba el contrato: argumentos de
`spawn`, entorno sin secretos y subconjunto del real, redimensionado acotado, eco y recarga, límite de salida por lectura, tope del
anillo, entrada acotada y UTF-8 inválido, cierre idempotente que libera el hilo lector, fin de proceso con código de salida, tope del
Hub, `has_children`, degradación sin `pywinpty`, estado del endpoint y que el extra no entra en los requisitos obligatorios ni se
importa a nivel de módulo. `tests/test_v10_pane_backend.py` sigue cubriendo el PTY POSIX real.

## NO probado (honesto)
- **ConPTY real no se ha probado**: este contenedor es Linux. La API de `winpty.PtyProcess` (`spawn(argv, cwd, env, dimensions=(filas, columnas))`,
  `read(n)` bloqueante con `EOFError` al cerrar, `write(str)`, `setwinsize(filas, columnas)`, `isalive()`, `terminate(force)`, `close(force)`,
  `exitstatus`, `pid`) está escrita de la documentación de pywinpty 2.x/3.x y del contrato del falso; versiones distintas pueden diferir
  (p. ej. si `read` devolviera `""` sin bloquear, el backend duerme ≤ 50 ms para no girar en vacío).
- Ejecutar el e2e `test_e2e_dock.py` en Windows; Windows 10 anterior a 1809 (sin ConPTY); PowerShell como shell por defecto; secuencias de
  escape/redimensionado con xterm.js reales sobre ConPTY; el cierre del árbol con `taskkill` y aplicaciones que se separan del grupo.
- Aislamiento en Windows: no hay sandbox; el terminal corre `normal` y la interfaz lo dice.
- `has_children` ve solo hijos directos (psutil `children()` no recursivo): un proceso nieto del shell no activa la confirmación de cierre.
- `pywinpty` NO está en los locks (`backend/locks/*-windows.txt`: hay que regenerarlos en Windows con hashes) ni en el instalador:
  quien lo quiera hace `pip install -r backend/requirements-extras.txt`. Decidir si se empaqueta es del usuario.
