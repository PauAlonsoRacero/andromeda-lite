# Logos de conectores y CLI (UI-01)

- **Origen**: paquete npm `simple-icons` (licencia **CC0-1.0**, dominio público). Solo se guarda el trazado del icono y su color
  en `frontend/src/data/brands.json`; lo genera `scripts/gen_brand_icons.py` a mano (no en el build).
- **Sin red**: los logos van dentro de la aplicación; nunca se descargan en tiempo de ejecución (probado en `tests/test_e2e_connectors.py`).
- **Marcas sin logo en la fuente** (AWS, Azure, Monday, Canva, Playwright, Context7, Firecrawl, DeepWiki, Microsoft Learn…): la
  interfaz dibuja un **monograma** con las iniciales, para que ninguna tarjeta quede sin icono.
- **Uso de marca**: CC0 cubre el dibujo, no la marca. Los nombres y logotipos son de sus propietarios y se usan solo para
  identificar el servicio al que se conecta el usuario (uso nominativo), sin sugerir patrocinio ni acuerdo. Si un titular pide
  retirar su logo, se quita su entrada del generador y pasa a monograma.
- **Cómo añadir una marca**: añadir `id → slug` en `SLUGS` de `scripts/gen_brand_icons.py` y ejecutarlo.
