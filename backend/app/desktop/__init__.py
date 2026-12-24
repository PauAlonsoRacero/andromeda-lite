"""app/desktop — lógica PURA y testable de la integración nativa (PMN-019…030).

Nada aquí importa `webview`, ni abre ventanas, ni toca el SO: son decisiones (entrada → salida tipada) que `desktop.py`
consume a través de adaptadores finos con detección de capacidades. Lo que exige macOS/Windows reales NO está probado:
cada módulo lo dice en su docstring.
"""
