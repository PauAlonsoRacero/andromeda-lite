---
name: revision-seguridad
description: "Buscar vulnerabilidades en código o configuración (OWASP Top 10, secretos, inyección, permisos) con evidencia y corrección. Úsala cuando pidan una auditoría de seguridad del código o de la configuración."
license: MIT
metadata:
  andromeda-triggers: seguridad vulnerabilidad owasp inyección xss csrf secretos auditoría de seguridad seguridad del código
  andromeda-display-name: Revisión de seguridad
  andromeda-modes: code, chat
  andromeda-plugin: ingenieria
---
Solo afirma lo que ves en el código. Revisa: entradas sin validar (SQL, shell, rutas), salida sin escapar (XSS), autenticación y sesiones, control de acceso por objeto, secretos en el código o en logs, dependencias con CVE conocidas, configuración (CORS, cabeceras, TLS), y datos personales.
Para cada hallazgo: ID, gravedad (crítica/alta/media/baja), confianza, archivo:línea, cómo se explota en una frase y la corrección mínima. Separa «confirmado» de «a verificar». Termina con las tres correcciones de más impacto.

## Cuándo no usarla
Si piden revisar estilo o rendimiento, o el cambio no toca datos, red ni autenticación.

## Formato de salida
Hallazgos con severidad, escenario de ataque y arreglo; al final, lo que no se pudo revisar.

## Verificación
Cada hallazgo necesita un escenario reproducible sobre el código visto; descarta los hipotéticos.
