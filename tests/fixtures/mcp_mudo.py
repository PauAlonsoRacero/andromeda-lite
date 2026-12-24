"""Servidor MCP falso que arranca y NUNCA responde al handshake (para probar la limpieza tras un fallo). Escribe su pid en argv[1]."""
import os
import sys
import time

open(sys.argv[1], "w", encoding="utf-8").write(str(os.getpid()))
while True:
    time.sleep(0.2)
