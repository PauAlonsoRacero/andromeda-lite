# Conformidad de aislamiento por plataforma (P72)

Contrato observado (`core/isolation.contract`): `isolated` = escritura confinada al proyecto **y** red bloqueada. Nada más cuenta.

| backend | SO | escritura | lectura | red | límites | cancelar árbol | ¿aislado? |
|---|---|---|---|---|---|---|---|
| host / off | todos | sin confinar | todo | abierta | no | grupo de procesos (POSIX) · taskkill /T (Windows) | **no** |
| bwrap | Linux | proyecto | mínima | bloqueada | no | sí (--die-with-parent + grupo) | sí |
| unshare | Linux | sin confinar | todo | bloqueada | no | grupo | **no** |
| seatbelt | macOS | proyecto + temporales | casi todo, sin ~/.ssh… | bloqueada | no | grupo | sí |
| appcontainer | Windows | proyecto | mínima | bloqueada | Job | Job | sí |
| jobobject | Windows | sin confinar | todo | abierta | Job | Job | **no** |
| wsl | Windows | ve /mnt/c | todo | abierta | no | desconocido | **no** |
| contenedor (P38) | todos | /workspace :ro (rw si aprobado) | imagen | none | sí | kill+rm | sí, si el motor responde |

Reglas: un backend configurado pero detenido (p. ej. Docker sin demonio) es «detenido» y NO aislado; sin medición (tras reinicio) todo
es «desconocido»; `require()` da el motivo exacto cuando falta una garantía y la ejecución se bloquea (`ANDROMEDA_SANDBOX=required`).
Las credenciales nunca llegan por entorno (`minimal_env`).

**Hallazgo corregido (S-P72):** `run_argv` solo mataba el proceso directo al expirar y no mataba nada al cancelar: un nieto
sobrevivía y, como heredaba la tubería, la llamada se COLGABA hasta que muriera (medido: límite 1,5 s → colgada > 8 s). Ahora
grupo propio (`start_new_session`) y `kill_tree` en expiración y cancelación. Regresión: `tests/test_p72_aislamiento.py`.

Probado de verdad: Linux (host/off, fixtures hostiles, nieto tras expirar y tras cancelar). **NO probado**: bwrap real en este
contenedor, Seatbelt (macOS), AppContainer/Job/taskkill (Windows), WSL y Docker reales.
