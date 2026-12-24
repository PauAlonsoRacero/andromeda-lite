"""environments — motores puros de los entornos (capa 4, ejecución): sistema de diseño, Blueprint y generadores de archivos.

Paquete hoja: no importa rutas, plano de control, arnés ni `artifacts`. Quien guarda, valida y versiona es `artifacts`; quien orquesta al
modelo es `control_plane/studio.py`. Cada motor recibe datos y un estilo resuelto (`design_system.Style`) y devuelve bytes o JSON."""
