---
name: respuesta-incidente-seguridad
description: "Gestiona un incidente de seguridad (equipo hackeado, malware, ransomware, cuenta comprometida, fuga de datos) siguiendo NIST SP 800-61: triaje y severidad, contención, evidencias con cadena de custodia, erradicación, recuperación y notificación de brechas en 72 horas. Úsala cuando crean que les han hackeado, haya malware o ransomware o sufran una brecha de datos."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file search_files run_analysis write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Respuesta a incidentes de seguridad"
  andromeda-triggers: "hackeado hackeada me han hackeado ransomware malware virus ficheros cifrados cifrando brecha de datos fuga de datos filtración de datos cuenta robada contención cadena de custodia forense evidencias evidence dfir nist 800-61 security breach hacked m'han hackejat bretxa de dades"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering-team/skills/incident-response"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Primero contener y preservar; después investigar. Andromeda guía y documenta: las acciones sobre los sistemas las ejecuta la persona.

1. **Triaje** (minutos): qué se vio, dónde, desde cuándo, qué datos o sistemas toca. Severidad: SEV1 ransomware confirmado o extracción de datos activa; SEV2 acceso no autorizado confirmado o credenciales con privilegios; SEV3 sospecha sin confirmar o malware contenido; SEV4 alerta sin impacto. Descarta falsos positivos conocidos (copias, escáneres, tareas programadas).
2. **Contención** sin destruir pruebas: aislar el equipo de la red (no apagarlo), deshabilitar cuentas, revocar tokens y claves, bloquear IP o dominios. Cada acción con su hora UTC.
3. **Evidencias**, de más a menos volátil: memoria, procesos y conexiones (ps, ss), sesiones y hora del sistema; después discos y registros. Cada evidencia con hash SHA-256, hora, herramienta, quién la tomó y sus traspasos (cadena de custodia). Se trabaja sobre copias.
4. **Análisis**: línea temporal con `read_file` y `search_files` sobre los registros y `run_analysis` para cruzar eventos; vector de entrada, alcance y persistencia.
5. **Erradicación y recuperación**: quitar la persistencia, cerrar el vector, rotar credenciales, restaurar desde una copia limpia verificada y vigilar si reaparece.
6. **Notificación**: si hay datos personales, valorar notificar a la autoridad de control (en España, la AEPD) en 72 horas desde que se conoce la brecha (art. 33 RGPD) y a los afectados si el riesgo es alto (art. 34); además, al CSIRT de referencia (INCIBE-CERT o CCN-CERT) según el caso.
7. **Lecciones aprendidas** con `write_file`: causa raíz, qué funcionó y acciones con responsable.

## Ejemplo
Ficheros cifrados en el servidor de archivos a las 03:12 UTC → SEV1: desconectar el servidor de la red, deshabilitar la cuenta de servicio usada, preservar memoria y registros, verificar copias offline antes de restaurar y valorar la notificación a la AEPD antes de 72 h.

## Cuándo no usarla
Para una caída o un error de producción sin indicios de ataque (respuesta a incidentes) o para buscar amenazas en registros sin incidente abierto (caza de amenazas).

## Formato de salida
Ficha: severidad, línea temporal UTC, acciones de contención, evidencias con hash, decisión de notificación y siguientes pasos.

## Verificación
Cada evidencia tiene hash y custodia, cada acción su hora, y la decisión de notificar está razonada con su fecha límite.
