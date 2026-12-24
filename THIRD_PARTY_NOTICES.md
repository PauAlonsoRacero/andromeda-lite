# Avisos de terceros (THIRD_PARTY_NOTICES)

Generado por `scripts/license_inventory.py --write`; **no lo edites a mano**. Andromeda Lite es MIT (ver `LICENSE`). Lista las dependencias que se distribuyen (Python según `backend/locks/`, npm de producción) con su licencia declarada y la política aplicada. El texto completo de cada licencia va con el paquete correspondiente.

Política: permisivas (MIT, BSD, Apache-2.0, ISC, PSF, OFL…) admitidas · copyleft débil (MPL, LGPL…) con aviso · copyleft fuerte (GPL, AGPL, SSPL, EUPL, BUSL, CC-BY-NC/SA) y paquetes sin licencia declarada: NO permitidos salvo excepción escrita.

## Avisos y excepciones

| Paquete | Versión | Licencia | Motivo |
|---|---|---|---|
| certifi | 2026.10.18 | Mozilla Public License 2.0 (MPL 2.0) | copyleft débil: sin modificar ni copiar su código; revisar al incorporar cambios |
| fqdn | 1.6.0 | MPL-2.0 | copyleft débil: sin modificar ni copiar su código; revisar al incorporar cambios |
| pyinstaller | 6.22.3 | GNU General Public License v2 (GPLv2) | ADR-017: GPL-2.0 con excepción del bootloader; solo herramienta de construcción, no se redistribuye aparte |
| pyinstaller-hooks-contrib | 2026.8 | Apache Software License; GNU General Public License v2 (GPLv2) | ADR-017: doble Apache-2.0 / GPL-2.0; solo herramienta de construcción |
| pypdfium2 | 5.14.0 | BSD-3-Clause, Apache-2.0, dependency licenses | REVISIÓN HUMANA PENDIENTE: declara «BSD-3-Clause, Apache-2.0, dependency licenses» (las de PDFium y dependencias empaquetadas); sin ADR |
| tld | 0.13.2 | MPL-1.1 OR GPL-2.0-only OR LGPL-2.1-or-later | ADR-005: licencia triple MPL-1.1 / GPL-2.0 / LGPL-2.1; se usa bajo la alternativa no fuerte |
| tqdm | 4.70.1 | MPL-2.0 AND MIT | copyleft débil: sin modificar ni copiar su código; revisar al incorporar cambios |

## Python

| Paquete | Versión | Licencia |
|---|---|---|
| altgraph | 0.17.5 | MIT License |
| annotated-doc | 0.0.5 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.15.1 | MIT |
| arrow | 1.4.0 | Apache Software License |
| attrs | 26.1.0 | MIT |
| av | 19.0.2 | BSD-3-Clause |
| babel | 2.18.0 | BSD License |
| boolean-py | 5.0 | BSD-2-Clause |
| bottle | 0.13.4 | MIT License |
| certifi | 2026.10.18 | Mozilla Public License 2.0 (MPL 2.0) |
| cffi | 2.1.1 | MIT-0 |
| chardet | 7.7.0 | 0BSD |
| charset-normalizer | 3.5.2 | MIT |
| click | 8.5.0 | BSD-3-Clause |
| clr-loader | 0.3.1 | MIT |
| colorama | 0.4.6 | BSD License |
| colorlog | 6.12.0 | MIT License |
| courlan | 1.4.0 | Apache-2.0 |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause |
| ctranslate2 | 4.8.3 | MIT |
| cyclonedx-bom | 7.6.0 | Apache Software License |
| cyclonedx-python-lib | 11.14.0 | Apache Software License |
| dateparser | 1.4.3 | BSD-3-Clause |
| defusedxml | 0.7.1 | Python Software Foundation License |
| et-xmlfile | 2.0.0 | MIT License |
| fastapi | 0.149.0 | MIT |
| faster-whisper | 1.2.1 | MIT License |
| filelock | 4.3.0 | MIT |
| flatbuffers | 25.12.19 | Apache Software License |
| fqdn | 1.6.0 | MPL-2.0 |
| fsspec | 2026.9.0 | BSD-3-Clause |
| h11 | 0.16.0 | MIT License |
| hf-xet | 1.7.0 | Apache-2.0 |
| htmldate | 1.11.0 | Apache-2.0 |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpcore2 | 2.15.1 | BSD-3-Clause |
| httptools | 0.9.0 | MIT |
| httpx | 0.28.1 | BSD License |
| httpx2 | 2.15.1 | BSD-3-Clause |
| huggingface-hub | 2.2.0 | Apache Software License |
| idna | 3.20 | BSD-3-Clause |
| isoduration | 20.11.0 | ISC License (ISCL) |
| jaraco-classes | 3.4.0 | MIT License |
| jaraco-context | 6.1.2 | MIT |
| jaraco-functools | 4.6.0 | MIT |
| jeepney | 0.9.0 | MIT |
| jsonpointer | 3.12 | BSD-3-Clause |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| justext | 3.0.2 | BSD License |
| keyring | 25.7.0 | MIT |
| lark | 1.3.1 | MIT License |
| license-expression | 30.4.4 | Apache-2.0 |
| lxml | 6.1.3 | BSD-3-Clause |
| lxml-html-clean | 0.4.7 | BSD-3-Clause |
| macholib | 1.16.4 | MIT License |
| more-itertools | 11.2.1 | MIT |
| numpy | 2.5.4 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| onnxruntime | 1.31.0 | MIT License |
| openpyxl | 3.1.5 | MIT License |
| opentelemetry-api | 1.45.2 | Apache-2.0 |
| packageurl-python | 0.17.6 | MIT License |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pdfminer-six | 20260107 | MIT |
| pdfplumber | 0.11.10 | MIT License |
| pefile | 2024.8.26 | MIT |
| pillow | 13.0.0 | MIT-CMU |
| pip-requirements-parser | 32.0.1 | MIT |
| protobuf | 7.36.2 | 3-Clause BSD License |
| proxy-tools | 0.1.0 | MIT License |
| psutil | 7.2.2 | BSD-3-Clause |
| py-serializable | 2.2.0 | Apache Software License |
| pycparser | 3.11 | BSD-3-Clause |
| pydantic | 2.14.1 | MIT |
| pydantic-core | 2.50.1 | MIT |
| pydantic-settings | 2.16.0 | MIT |
| pyinstaller | 6.22.3 | GNU General Public License v2 (GPLv2) |
| pyinstaller-hooks-contrib | 2026.8 | Apache Software License; GNU General Public License v2 (GPLv2) |
| pyobjc-core | 12.2.2 | MIT |
| pyobjc-framework-cocoa | 12.2.2 | MIT |
| pyobjc-framework-quartz | 12.2.2 | MIT |
| pyobjc-framework-security | 12.2.2 | MIT |
| pyobjc-framework-uniformtypeidentifiers | 12.2.2 | MIT |
| pyobjc-framework-webkit | 12.2.2 | MIT |
| pyparsing | 3.3.3 | MIT |
| pypdf | 7.4.2 | BSD-3-Clause |
| pypdfium2 | 5.14.0 | BSD-3-Clause, Apache-2.0, dependency licenses |
| python-dateutil | 2.9.0.post0 | BSD License; Apache Software License |
| python-docx | 1.2.0 | MIT License |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| python-multipart | 0.0.32 | Apache-2.0 |
| python-pptx | 1.0.2 | MIT License |
| pythonnet | 3.2.1 | MIT |
| pytz | 2026.5 | MIT License |
| pywebview | 6.2.1 | BSD License |
| pywin32-ctypes | 0.2.3 | BSD-3-Clause |
| pyyaml | 6.0.3 | MIT License |
| referencing | 0.37.0 | MIT |
| regex | 2026.9.29 | Apache-2.0 AND CNRI-Python |
| reportlab | 5.0.1 | BSD License |
| rfc3339-validator | 0.1.4 | MIT License |
| rfc3986-validator | 0.1.1 | MIT License |
| rfc3987-syntax | 1.1.0 | MIT |
| rpds-py | 2026.9.1 | MIT |
| secretstorage | 3.5.0 | BSD-3-Clause |
| setuptools | 84.2.0 | MIT |
| six | 1.17.0 | MIT License |
| sortedcontainers | 2.4.0 | Apache Software License |
| starlette | 1.9.0 | BSD-3-Clause |
| tld | 0.13.2 | MPL-1.1 OR GPL-2.0-only OR LGPL-2.1-or-later |
| tokenizers | 0.23.3 | Apache Software License |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| trafilatura | 2.3.1 | Apache-2.0 |
| truststore | 0.10.5 | MIT |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.4 | MIT |
| tzdata | 2026.5 | Apache-2.0 |
| tzlocal | 5.4.4 | MIT |
| uri-template | 1.3.0 | MIT License |
| urllib3 | 2.8.0 | MIT |
| uvicorn | 0.54.0 | BSD-3-Clause |
| uvloop | 0.23.0 | Apache Software License; MIT License |
| watchfiles | 1.3.0 | MIT License |
| webcolors | 25.10.0 | BSD License |
| websockets | 17.3 | BSD-3-Clause |
| xlsxwriter | 3.2.9 | BSD License |

## npm (producción)

| Paquete | Versión | Licencia |
|---|---|---|
| @floating-ui/core | 1.8.1 | MIT |
| @floating-ui/dom | 1.8.1 | MIT |
| @floating-ui/utils | 0.2.13 | MIT |
| @fontsource/inter | 5.3.0 | OFL-1.1 |
| @fontsource/inter-tight | 5.3.0 | OFL-1.1 |
| @fontsource/jetbrains-mono | 5.3.0 | OFL-1.1 |
| @fontsource/playfair-display | 5.3.0 | OFL-1.1 |
| @types/trusted-types | 2.0.7 | MIT |
| @xterm/addon-fit | 0.11.0 | MIT |
| @xterm/addon-search | 0.16.0 | MIT |
| @xterm/addon-web-links | 0.12.0 | MIT |
| @xterm/xterm | 6.0.0 | MIT |
| agent-base | 6.0.2 | MIT |
| asynckit | 0.4.0 | MIT |
| axios | 1.22.0 | MIT |
| call-bind-apply-helpers | 1.0.2 | MIT |
| combined-stream | 1.0.8 | MIT |
| commander | 15.1.0 | MIT |
| csstype | 3.2.4 | MIT |
| debug | 4.4.3 | MIT |
| delayed-stream | 1.0.0 | MIT |
| dompurify | 3.5.1 | (MPL-2.0 OR Apache-2.0) |
| dunder-proto | 1.0.1 | MIT |
| es-define-property | 1.0.1 | MIT |
| es-errors | 1.3.0 | MIT |
| es-object-atoms | 1.1.2 | MIT |
| es-set-tostringtag | 2.1.0 | MIT |
| follow-redirects | 1.16.3 | MIT |
| form-data | 4.0.6 | MIT |
| function-bind | 1.1.2 | MIT |
| get-intrinsic | 1.3.0 | MIT |
| get-proto | 1.0.1 | MIT |
| gopd | 1.2.0 | MIT |
| has-symbols | 1.1.0 | MIT |
| has-tostringtag | 1.0.2 | MIT |
| hasown | 2.0.4 | MIT |
| highlight.js | 11.12.0 | BSD-3-Clause |
| https-proxy-agent | 5.0.1 | MIT |
| katex | 0.19.1 | MIT |
| marked | 18.4.0 | MIT |
| math-intrinsics | 1.1.0 | MIT |
| mime-db | 1.52.0 | MIT |
| mime-types | 2.1.35 | MIT |
| ms | 2.1.3 | MIT |
| seroval | 1.6.12 | MIT |
| seroval-plugins | 1.6.12 | MIT |
| solid-js | 1.9.20 | MIT |

## Componentes incluidos o instalados aparte

| Componente | Versión | Licencia | Nota |
|---|---|---|---|
| Ollama | ver packaging/ollama.lock.json | MIT | Se instala como programa aparte; no se enlaza. |
| Piper (voz neuronal) | descarga opcional, versión fijada en tts_neural.py | MIT (incluye espeak-ng, GPL-3.0) | Programa aparte que el usuario descarga con consentimiento; no va en el instalable ni se enlaza. |
| Bitstream Vera (fuente, vía reportlab) | — | Bitstream Vera License | Se incrusta en los PDF generados; permite uso y redistribución. |

## Antes de incorporar código externo

1. Comprueba su licencia leyendo el archivo de licencia del proyecto (no el README ni lo que diga un tercero).
2. Sin licencia: no se copia. AGPL/GPL: no se enlaza ni se copia; solo como proceso externo con interfaz estable.
3. Las ideas pueden reutilizarse; el código no sin comprobar compatibilidad. Si se admite, añade la dependencia al lock y regenera este archivo.
