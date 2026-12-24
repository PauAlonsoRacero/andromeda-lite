# Notas de la 1.2 y diseños

Estas notas acompañan a la versión 1.2.0 (serie <!-- version:series -->1.2.x<!-- /version -->). El resumen está en el [CHANGELOG](../../CHANGELOG.md). Aquí, lo que cambia en el estudio, la guía, la documentación y el lanzamiento.

## Qué cambia para ti
- **Estudio de artefactos.** En Artefactos → Estudio creas y editas documentos, presentaciones, diseños, paneles de datos y pizarras. Cada cambio guarda una revisión y puedes volver atrás; si tú y el asistente tocáis lo mismo a la vez, eliges qué versión conservar y la otra no se pierde. Exportas a Markdown, HTML, Word, PDF, PowerPoint, SVG, PNG o JSON según el tipo; cada archivo exportado se reabre y se comprueba antes de entregártelo.
- **Guía por tareas.** En Ajustes → Guía hay trece tareas con un ejemplo que puedes copiar, lo que necesitas y su límite real, con buscador y enlaces desde Artefactos y Proyectos. La misma guía está en [docs/guia](../guia/README.md).
- **Actualizaciones más honestas.** La comprobación lee solo las releases del repositorio oficial, comprueba la firma de `SHA256SUMS` (no solo el hash), enseña las notas sin HTML ni enlaces peligrosos y no hace ruido si no hay conexión. Mientras no exista la clave de firma de producción, la app dice que no puede comprobar la autoría.
- **Docker más seguro.** Contenedores sin root, sin capacidades, con la raíz en solo lectura y límites de recursos; la configuración se monta en solo lectura y Ollama no se publica en la red ([guía](../desplegar-docker.md)). Corregido: los datos del contenedor ahora van siempre al volumen `andromeda_data`, y el contenedor se considera vivo aunque Ollama aún no esté.
- **Documentación.** README nuevo (inglés y español), guías de plugins ([docs/plugins](../plugins/README.md)) y de arquitectura y amenazas ([docs/arquitectura](../arquitectura/README.md)), y un comprobador de enlaces y versión (`scripts/check_docs.py`).

## Diseños
La aplicación tiene tres diseños, que eliges en Ajustes → Apariencia. Ninguno reemplaza a los demás.
| Diseño | Qué es |
|---|---|
| **1.0** | El aspecto original. Congelado: sus reglas de estilo tienen huella y una prueba falla si cambian sin querer. |
| **1.1** | Interfaz inspirada en macOS: barra lateral flotante translúcida, acentos azul sistema, claro y oscuro, con paleta propia en Incógnito. Congelado igual que 1.0. |
| **1.2** | El diseño nuevo, construido sobre 1.1 y aislado en su propia hoja de estilos (`design12.css`) para no tocar a los otros dos. |

## Para quien publica
- La puerta de lanzamiento (`scripts/release_gate.py`) reúne las condiciones de salida y registra la evidencia; solo se puede eximir una condición con una entrada para esa versión y con motivo en `docs/releases/waivers.json`, y las exenciones salen en las notas de la release.
- Los instaladores de Windows y macOS siguen **sin firmar** hasta que existan credenciales; `SHA256SUMS` solo se firma si el secreto `ANDROMEDA_UPDATE_SIGNING_KEY` existe. Ver [docs/dev/rel04-firma-sbom.md](../dev/rel04-firma-sbom.md).

## Límites conocidos
- Todo lo anterior se probó en Linux. No se ha ejecutado en macOS/WKWebView, Windows/WebView2, un runner de GitHub ni con `docker compose up`.
- El estudio no tiene control de cambios al estilo Word, comentarios, animaciones ni imágenes arrastrables en las diapositivas.
