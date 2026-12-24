# Licencias de dependencias nuevas (trabajo 1.4, fases 5–11)

Solo se admiten MIT, Apache-2.0 y BSD. Nada de esto se instala por defecto salvo lo marcado.

| Dependencia | Para qué | Licencia | Estado |
|---|---|---|---|
| **Pillow** | Saneado de imágenes (9.4: re-codificar a PNG sin EXIF/ICC/texto) | **HPND** (permisiva, «MIT-CMU»), no está en la lista MIT/Apache/BSD | **Pendiente de tu OK.** Opcional: sin Pillow solo se comprueba la cabecera y `sanitized=False` (se avisa al usuario). |
| `cryptography` | Firma Ed25519 y cifrado (11.3 Compartir) | Apache-2.0 o BSD-3 | Ya estaba en `requirements-extras.txt` (opcional). Sin ella el paquete no se firma ni se cifra y se dice. |
| `stable-diffusion.cpp` | Generación de imágenes (9.5) | MIT (según la investigación; **no leí su LICENSE hoy**) | **Proceso externo**: ni se enlaza ni se empaqueta. Los pesos del modelo los pone el usuario viendo su licencia. |
| `pyrage` / `age` | Cifrado del paquete (propuesto en el maestro) | MIT | **No se usa**: no estaba instalado; se cifra con scrypt + AES-GCM de `cryptography`. |
| Typst 0.15.2 | PDF editorial de los entornos (1.2) | Apache-2.0 | Complemento que se descarga al pedirlo; no va en el paquete. |
| Touying, CeTZ y Fletcher | Presentaciones técnicas (1.2) | MIT · **LGPL-3.0** (CeTZ) · MIT | Complemento aparte, que piden los requisitos del encargo. No se enlaza ni se empaqueta: Typst lo lee como fuente. |
| RF-DETR Seg nano (ONNX, conversión de la comunidad del modelo de Roboflow) | Reconocer objetos para recortar (1.2) | Apache-2.0 | Complemento que se descarga al pedirlo. |

Prohibidos y no usados: OmniParser v2 (detector AGPL-3.0), MinerU (licencia propia), reranker/embeddings Jina, xLAM-2, EmbeddingGemma/FunctionGemma, PyMuPDF, y código de Open WebUI / LM Studio / Claude Code / Cursor.
