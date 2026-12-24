#!/usr/bin/env python3
"""check_ollama_exposure.py — REL-03: ¿está Ollama escuchando en una dirección alcanzable desde la red?

Prueba una conexión TCP al puerto de Ollama (11434) en cada dirección IPv4 de este equipo. Aceptable: el bucle local (127.x) y, si se indica
con --allow-subnet, la puerta de enlace de la red del compose (172.28.0.0/24). Cualquier otra dirección que responda = Ollama expuesto
(p. ej. OLLAMA_HOST=0.0.0.0). Sale con 1 en ese caso. Solo comprueba ESTE equipo: no sustituye a un cortafuegos ni a un escaneo desde fuera.

    python scripts/check_ollama_exposure.py [--port 11434] [--allow-subnet 172.28.0.0/24]
"""
from __future__ import annotations

import argparse
import ipaddress
import socket
import sys


def direcciones() -> list[str]:
    import psutil
    return sorted({a.address for v in psutil.net_if_addrs().values() for a in v if a.family == socket.AF_INET})


def expuestas(port: int, permitidas: list[str], addrs: list[str] | None = None, timeout: float = 1.0) -> list[str]:
    redes = [ipaddress.ip_network(x) for x in permitidas]
    out = []
    for ip in addrs if addrs is not None else direcciones():
        ia = ipaddress.ip_address(ip)
        if ia.is_loopback or any(ia in r for r in redes):
            continue
        try:
            with socket.create_connection((ip, port), timeout=timeout):
                out.append(ip)
        except OSError:
            pass
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=11434)
    p.add_argument("--allow-subnet", action="append", default=[])
    a = p.parse_args(argv)
    malas = expuestas(a.port, a.allow_subnet)
    for ip in malas:
        print(f"✗ Ollama responde en {ip}:{a.port}: está expuesto fuera del bucle local")
    print("Ollama: " + ("no expuesto en este equipo" if not malas else "EXPUESTO"))
    return 1 if malas else 0


if __name__ == "__main__":
    sys.exit(main())
