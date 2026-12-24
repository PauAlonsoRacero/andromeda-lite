# Lite y Pro

**Lite** es este repositorio: gratis, con licencia MIT y con un modelo local trabajando cada vez, elegido según la potencia y la dificultad del mensaje. **Pro** es una edición comercial aparte.

| | Lite | Pro |
|---|---|---|
| Chat, memoria, archivos y entornos | Sí | Sí |
| Andromeda Code, línea de comandos y conectores | Sí | Sí |
| Modelos locales, de uno en uno | Sí | Sí |
| Varios modelos a la vez y fusión de respuestas | — | Sí |
| Ajuste fino (fine-tuning) dentro de la app | — | Sí |
| Varios usuarios y observabilidad de equipo | — | Sí |

En el código, las rutas de Pro no se registran en Lite y quedan fuera del paquete. Lo comprueban `tests/test_frontera_lite_pro_14_8.py` y `tests/test_frontera_excluye_pro_14_8b.py`: ningún módulo nuevo de Lite puede depender de código de Pro.
