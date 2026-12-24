---
name: entorno-de-preproduccion
description: "Prepara un entorno de pruebas con máquinas virtuales para validar cambios antes de llevarlos a producción: topología y direccionamiento, snapshots, información de prueba anonimizada, instalación reproducible, pruebas con criterios de aceptación, evidencias y destrucción del entorno. Úsala cuando pidan montar un entorno de pruebas o preproducción con VM, validar un cambio antes de producción o hacer una prueba de concepto de infraestructura."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Entorno de pruebas y preproducción"
  andromeda-triggers: "entorno de pruebas preproducción máquina virtual máquinas virtuales virtualbox vmware proxmox snapshot instantánea prueba de concepto poc de infraestructura red aislada información de prueba anonimizada validar el cambio antes de producción entorn de proves màquina virtual"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Un laboratorio separado de producción, reproducible y desechable. Andromeda diseña y documenta; la persona crea las máquinas y ejecuta las órdenes.

1. **Objetivo y criterios de aceptación**: qué cambio se valida y qué resultado lo da por bueno.
2. **Aislamiento**: red propia solo-anfitrión o interna, sin conexión a producción; sin credenciales reales ni datos personales (datos de prueba sintéticos o anonimizados).
3. **Topología**: máquinas, sistemas, versiones iguales a producción, direccionamiento y nombres en una tabla.
4. **Recursos**: CPU, memoria y disco por máquina y total, comprobados contra el equipo anfitrión.
5. **Construcción reproducible**: orden de instalación y configuración en un guion o lista; snapshot limpio al terminar cada fase.
6. **Pruebas**: caso, procedimiento, resultado esperado y real, con captura o salida como evidencia.
7. **Retroceso**: vuelve al snapshot ante un fallo; anota el fallo antes de revertir.
8. **Cierre**: informe de resultados, aprobación del cambio con el responsable y destrucción de las VM y datos del laboratorio.

## Ejemplo
Validar la actualización de Samba: dos VM (servidor 10.10.0.10 y cliente) en red interna, versión igual a producción, snapshot «base»; prueba: acceso del grupo Ventas al recurso, esperado: lectura y escritura, real: correcto (captura 3); cierre: informe al CAB y destrucción de las VM.

## Cuándo no usarla
Para operar producción, bastionar un servidor (hardening) o escribir reglas de red (redes y cortafuegos).

## Formato de salida
Tabla de topología, procedimiento de montaje, tabla de pruebas (caso | esperado | real | evidencia) y checklist de cierre.

## Verificación
El laboratorio no toca producción ni usa datos reales, cada prueba tiene criterio y evidencia y al final se destruye lo creado.
