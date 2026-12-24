"""Gestor de paquetes falso para los tests de instalación de lenguajes: imprime progreso como lo hacen apt, winget y brew."""
import sys
import time

modo = sys.argv[1]
if modo == "apt":
    for n in (0, 40, 100):
        print(f"dlstatus:1:{n}.0:Descargando", flush=True); time.sleep(0.05)
    for n in (10, 60, 100):
        print(f"pmstatus:fake:{n}.0:Instalando", flush=True); time.sleep(0.05)
elif modo == "winget":
    for n in (5, 50, 100):
        sys.stdout.write(f"  ████▒▒  {n} %\r"); sys.stdout.flush(); time.sleep(0.05)
    print("Instalado correctamente")
elif modo == "fail":
    print("E: sudo: a password is required")
    sys.exit(1)
elif modo == "slow":
    print("  10 %", flush=True)
    time.sleep(30)
