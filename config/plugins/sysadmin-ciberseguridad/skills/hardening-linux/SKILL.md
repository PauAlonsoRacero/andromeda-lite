---
name: hardening-linux
description: "Bastiona un servidor Linux paso a paso y con verificación: actualizaciones, usuarios y sudo, SSH solo con claves, cortafuegos con entrada denegada, servicios mínimos, permisos, registros y auditoría, fail2ban y copias. Úsala cuando pidan asegurar, endurecer o bastionar un servidor Linux o revisar su sshd_config, servicios o permisos."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Bastionado de servidores Linux"
  andromeda-triggers: "hardening bastionar bastionado bastiona endurecer asegurar linux sshd_config ssh con claves fail2ban auditd lynis cis benchmark suid unattended-upgrades bastionament"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Andromeda no cambia tu sistema: revisa los archivos y salidas que copies al proyecto y prepara los cambios; los aplicas tú, con una segunda sesión SSH abierta por si algo falla.

Entorno de empresa: todo cambio lleva ticket aprobado por alguien distinto de quien lo ejecuta, se prueba en preproducción antes de producción y deja evidencia para la auditoría.

1. **Inventario**: distribución y versión, servicios a la escucha (ss -tulpn), usuarios con shell, miembros de sudo y tareas cron. Pide las salidas y léelas con `read_file`.
2. **Actualizaciones**: aplica las pendientes y activa las de seguridad automáticas (unattended-upgrades en Debian y Ubuntu, dnf-automatic en RHEL y derivadas).
3. **Usuarios**: uno personal con sudo; root sin acceso remoto; contraseñas largas; bloquea cuentas sin uso.
4. **SSH** (sshd_config): PermitRootLogin no, PasswordAuthentication no (después de probar la clave), PubkeyAuthentication yes, MaxAuthTries 3 y AllowUsers con la lista. Comprueba con sshd -t antes de reiniciar el servicio.
5. **Cortafuegos**: entrada denegada por defecto y solo los puertos necesarios (detalle en redes y cortafuegos).
6. **Superficie**: desactiva servicios que no se usan; revisa binarios SUID y archivos escribibles por todos; claves privadas con permisos 600.
7. **Registros y detección**: journald persistente, auditd con reglas para sudo y archivos sensibles, fail2ban para SSH y hora sincronizada.
8. **Kernel**: sysctl básicos (rp_filter, sin redirecciones ICMP, ASLR activo).
9. **Copias**: regla 3-2-1 y una restauración probada.
10. Entrega con `write_file` un script revisable o un checklist; si hay Lynis, pásalo antes y después y compara el índice.

## Ejemplo
sshd_config con PermitRootLogin yes y PasswordAuthentication yes → crear usuario con sudo, copiar la clave, probar el acceso en otra sesión, poner ambas en no, sshd -t y reiniciar ssh.

## Cuándo no usarla
Para escribir reglas de cortafuegos o diagnosticar la red (redes y cortafuegos), para contenedores (Docker y Compose) o para un incidente en curso.

## Formato de salida
Tabla control | estado actual | cambio | comando de verificación, y el script o checklist final.

## Verificación
Cada cambio tiene un comando que lo comprueba y el acceso SSH se probó en una segunda sesión antes de cerrar la primera.
