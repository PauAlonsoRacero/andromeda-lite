---
name: redes-y-firewall
description: "Diseña y diagnostica redes y cortafuegos: direccionamiento y subredes, VLAN, NAT, reglas de nftables, iptables o ufw para un servidor o una red con entrada denegada por defecto, y diagnóstico por capas con ip, ss, ping, traceroute, dig y tcpdump. Úsala cuando pidan calcular subredes, escribir reglas de cortafuegos o averiguar por qué no hay conexión entre equipos."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file run_analysis"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Redes y cortafuegos"
  andromeda-triggers: "cortafuegos firewall nftables iptables ufw firewalld subred subredes subnetting máscara de red cidr vlan nat traceroute tcpdump no hace ping no hay conexión puerto bloqueado tallafocs subxarxa xarxa"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Las reglas se escriben y revisan aquí; se aplican en el equipo con acceso de consola o con una vuelta atrás programada, para no quedarse fuera.

Entorno de empresa: todo cambio lleva ticket aprobado por alguien distinto de quien lo ejecuta, se prueba en preproducción antes de producción y deja evidencia para la auditoría.

**Direccionamiento**
1. Subredes: parte de cuántos equipos necesita cada segmento, elige el prefijo (un /26 da 62 equipos) y da red, primera y última IP útiles, difusión y puerta de enlace. Si hay muchos cálculos, compruébalos con `run_analysis` (módulo ipaddress).
2. VLAN por función (servidores, usuarios, invitados, gestión) y enrutamiento entre ellas solo para lo permitido.

**Cortafuegos**
3. Política por defecto: entrada DROP, reenvío DROP y salida según necesidad. Antes del DROP permite lo establecido y relacionado, el loopback y la gestión (SSH solo desde la red de administración).
4. Una regla por servicio con origen, destino, protocolo, puerto y un comentario del porqué. Registra lo descartado con límite de tasa.
5. NAT: enmascaramiento de salida y redirecciones de puerto solo hacia lo publicado.
6. Herramienta: nftables en sistemas actuales; iptables si el sistema ya lo usa; ufw o firewalld como capa sencilla. No mezcles dos en el mismo equipo.

**Diagnóstico por capas** (pide las salidas y léelas con `read_file`)
7. Interfaz y rutas: ip a, ip r. 8. Alcance: ping a la puerta de enlace, a una IP externa y a un nombre (separa red de DNS). 9. Camino: traceroute. 10. Nombres: dig. 11. Puerto: ss -tulpn en el servidor y prueba desde el cliente. 12. Si aún no se ve, tcpdump en los dos extremos.

## Ejemplo
192.168.10.0/24 para tres segmentos de hasta 50 equipos → /26: .0/26 (útiles .1–.62), .64/26 (.65–.126), .128/26 (.129–.190); queda libre .192/26.

## Cuándo no usarla
Para el bastionado general del servidor (bastionado Linux) o el montaje completo de una práctica en máquinas virtuales.

## Formato de salida
Tabla de subredes o conjunto de reglas comentado completo; en diagnósticos, tabla capa | prueba | resultado | conclusión.

## Verificación
Las subredes cuadran sin solaparse, la regla de gestión va antes del DROP y cada conclusión del diagnóstico se apoya en una salida real.
