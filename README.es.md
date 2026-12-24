<div align="center">

<img src="docs/media/banner.png" alt="Andromeda 1.2. Inteligencia que sigue siendo tuya." width="100%">

# Andromeda Lite

**Un espacio de trabajo con IA que funciona en tu propio ordenador.**<br>
Chat, un agente de programación y siete entornos para archivos de verdad, con modelos locales. Código abierto.

[![CI](https://github.com/PauAlonsoRacero/andromeda-lite/actions/workflows/ci.yml/badge.svg)](https://github.com/PauAlonsoRacero/andromeda-lite/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/PauAlonsoRacero/andromeda-lite?display_name=tag)](https://github.com/PauAlonsoRacero/andromeda-lite/releases)
[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-blue.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.13%2B-3776AB)
![Plataformas](https://img.shields.io/badge/macOS%20%7C%20Windows%20%7C%20Linux-lightgrey)

[Instalar](#instalar) · [Novedades](#novedades-de-la-12) · [Cifras](#la-12-en-cifras) · [Guía de uso](docs/guia/es/README.md) · [Cambios](CHANGELOG.md)

[English](README.md) · [Español](README.es.md)

</div>

https://github.com/user-attachments/assets/803cca6e-5188-4b74-bee8-f908bc7378f9

> **Estado: <!-- version:series -->1.2.x<!-- /version --> beta.** Los instaladores aún no están firmados y casi todas las pruebas se han hecho en Linux. Los [límites conocidos](#límites-conocidos) dicen qué falta por probar.

## Qué es

Andromeda ejecuta modelos de lenguaje en tu equipo con [Ollama](https://ollama.com) y añade lo que le falta a una ventana de chat:

- **Chat** con gráficos, archivos, una memoria que puedes abrir y editar, y un modelo elegido para cada mensaje.
- **Andromeda Code**, un agente de programación que reparte el trabajo entre especialistas y pregunta antes de hacer algo arriesgado.
- **Siete entornos** para crear y editar documentos, presentaciones, hojas de cálculo, diseños, pizarras, paneles de datos y páginas web.
- **Un comando de terminal** con el mismo motor y los mismos permisos, para scripts y CI.

Tus mensajes se responden en tu ordenador. La búsqueda web, abrir una página con `fetch_url`, los conectores remotos, la descarga de modelos y la comprobación de actualizaciones usan la red solo cuando los usas o los activas, y el modo *Sin red* los bloquea todos.

Seis idiomas de interfaz: español, inglés, alemán, chino, francés y catalán.

<p align="center">
  <img src="docs/media/shot-chat.jpg" alt="Chat con dos gráficos: la inflación de la zona euro y el tipo de depósito del BCE" width="880">
</p>

## Novedades de la 1.2

### Entornos

Pides una presentación y recibes una presentación, no un texto que habla de ella. Cada entorno es un editor de verdad, y Andromeda trabaja dentro contigo.

| Presentaciones | Datos |
|:--:|:--:|
| <img src="docs/media/shot-slides.jpg" alt="Una presentación abierta en el entorno de presentaciones" width="430"> | <img src="docs/media/shot-data.jpg" alt="Un panel de ventas con cifras y gráficos" width="430"> |
| **Documentos** | **Pizarra** |
| <img src="docs/media/shot-document.jpg" alt="Un informe trimestral abierto en el entorno de documentos" width="430"> | <img src="docs/media/shot-whiteboard.jpg" alt="Un mapa mental en la pizarra" width="430"> |

- **Primero, el esquema.** Reordena las secciones, cambia su diseño y luego crea. El resultado se revisa antes de guardarse.
- **Edita pidiéndolo o a mano.** Cambia una parte o el tono de todo el archivo. Cada cambio se puede deshacer.
- **Tus archivos siguen siendo tuyos.** Modifica un Word, PowerPoint o Excel que ya tengas y exporta a Office, PDF, Markdown, CSV, Excalidraw, HTML y más.
- **Tu estilo.** Nueve temas, una marca sacada de uno de tus archivos de Office o un `DESIGN.md` que el proyecto tiene que seguir.
- **Solo con mis fuentes.** Cada cifra se busca en tus archivos y se cita con su página o celda. Si no está, no aparece.
- **Crear a partir de esto.** Convierte lo que tienes abierto en un resumen de audio a dos voces, una calculadora, un panel, tarjetas de estudio o un cuestionario.

Más detalles: [los entornos de la 1.2](docs/entornos.md).

### Andromeda Code

Describe el cambio. El chat principal responde él mismo a las preguntas sencillas y reparte los encargos grandes entre cinco agentes: explorador, investigador, planificador, programador y revisor.

<p align="center">
  <img src="docs/media/shot-code.jpg" alt="Andromeda Code: el explorador lee el código, el programador hace dos cambios y ejecuta las pruebas" width="880">
</p>

- **Comprueba su trabajo.** Busca errores, abre las páginas que ha cambiado en un navegador real, en tamaño de escritorio y de móvil, y pide opinión a un revisor que solo ve los cambios.
- **Tú pones los límites.** Elige *Preguntar*, *Aceptar ediciones*, *Automático* o *Solo plan*, y añade tus propias reglas para permitir o denegar.
- **Hilos para trabajar en paralelo.** Cada uno tiene sus mensajes y su revisión, y puede tener su propia copia del repositorio.
- **Marcha atrás con un clic.** Deshaz un turno y la carpeta vuelve a como estaba.

Más detalles: [cómo funciona Andromeda Code](docs/code-orquestador.md).

### Skills y plugins

Las skills enseñan a Andromeda a hacer bien un trabajo: revisar código, analizar datos, escribir un Word. La 1.2 incluye **146** y elige las que necesita cada tarea.

- Las 62 skills principales pasan un linter estricto. `andromeda skill ablate` compara una skill activada y desactivada con tu propio modelo, y solo da el sello *verificada* si ayuda. Las seis que se han rehecho aún esperan esa medición.
- Los plugins declaran sus permisos exactos y pasan una prueba rápida al activarlos. Los conectores sin firmar siguen bloqueados.
- Trae tu configuración de Claude, Codex, Gemini o Cursor con `andromeda import`.

Más detalles: [skills y plugins](docs/guia-plugins-y-skills.md) · [catálogo](docs/catalogo-skills.md).

### La terminal, primero

Lo que hace la app se puede automatizar. El comando arranca el motor por sí solo si la app está cerrada, usa los mismos permisos y devuelve JSON limpio y códigos de salida estables.

```bash
andromeda -p "resume estas notas" --output-format json < notas.txt
andromeda run "arregla la prueba que falla" --approval accept-edits --max-turns 20
andromeda env create plan.json --theme tech_slate    # presentación a partir de un plan, sin modelo
andromeda env export <id> --out resultados.pptx
andromeda doctor                                     # qué funciona y qué no
```

También funciona al revés. El agente usa las herramientas que ya tienes, como `git`, `gh`, `docker`, `kubectl`, `aws`, `az` y `gcloud`, con un perfil de seguridad para cada una. Los editores y otros asistentes se conectan con `andromeda acp` y `andromeda mcp-serve`.

Más detalles: [guía de la línea de comandos](docs/cli.md).

### Un motor nuevo por dentro

La 1.2 reorganiza el backend en capas que dependen unas de otras en un solo sentido, y un script lo comprueba.

```mermaid
flowchart TB
    APP["App de escritorio"] --> API
    CLI["Terminal, editores, MCP"] --> API
    API["Rutas<br/>API local en 127.0.0.1"] --> CP["Plano de control<br/>permisos, políticas, trabajos"]
    CP --> H["Harness<br/>agentes, contexto, comprobaciones"]
    H --> EX["Ejecución<br/>herramientas, aislamiento"]
    H --> PR["Proveedores<br/>Ollama"]
    H --> DA["Datos<br/>memoria, archivos"]
    H --> EN["Entornos<br/>y visión"]
```

- **Una sola puerta para cada acción.** El modelo propone y la capa de permisos decide, venga la petición de la app, de la terminal o de un agente.
- **Un contexto que no crece de más.** Los resultados largos van a disco con un extracto en la conversación, la salida de los comandos se condensa y el principio de cada petición no cambia, para que el modelo reutilice su caché.
- **Comandos aislados.** En Linux con bubblewrap, los comandos solo escriben dentro del proyecto, sin red y sin ver tu carpeta personal. **No** es una máquina virtual.

Más detalles: [arquitectura, amenazas y plataformas](docs/arquitectura/README.md).

## La 1.2 en cifras

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/chart-in-numbers-dark.png">
    <img src="docs/media/chart-in-numbers-light.png" alt="12.735 pruebas automáticas, 1.022 operaciones de la API, 66 herramientas del agente, 146 skills incluidas, 7 entornos y 6 idiomas de interfaz" width="820">
  </picture>
</p>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/chart-memory-speed-dark.png">
    <img src="docs/media/chart-memory-speed-light.png" alt="Tiempo de búsqueda en la memoria, de la 1.1 a la 1.2: de 14,8 a 1,3 ms con 500 recuerdos, de 56,3 a 4 ms con 2.000 y de 146,6 a 10,5 ms con 5.000" width="820">
  </picture>
</p>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/chart-tokens-dark.png">
    <img src="docs/media/chart-tokens-light.png" alt="Salida de comandos que se quita antes de llegar al modelo: pruebas correctas 99 %, linter 96 %, git diff 83 %, lista de archivos 75 %, búsqueda 69 %" width="820">
  </picture>
</p>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/chart-context-reuse-dark.png">
    <img src="docs/media/chart-context-reuse-light.png" alt="Tokens releídos en una tarea simulada de Andromeda Code: un 54 % menos con 32k de contexto, un 60 % menos con 65k y un 31 % menos con 196k" width="820">
  </picture>
</p>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/chart-tests-dark.png">
    <img src="docs/media/chart-tests-light.png" alt="Pruebas del backend: 1.273 en la 1.1 y 12.735 en la 1.2" width="820">
  </picture>
</p>

**Probado en un Mac real.** En un MacBook Pro M4 Max de 48 GB, Andromeda Code en modo automático corrigió un error, añadió una función con pruebas e hizo un cambio en dos archivos. Los tres encargos, pequeños, llevaron 73 segundos en total con `nemotron-3.5-lightning:30b`, y los tres superaron comprobaciones que el modelo no veía. Fue una sola pasada.

Los datos de cada gráfico, y cómo se obtuvieron, están en [`readme_datos.json`](docs/media/readme_datos.json).

## Instalar

Necesitas [Ollama](https://ollama.com/download) y un modelo. `ollama pull qwen3.5:4b` es uno ligero para empezar. Funciona sin tarjeta gráfica, pero despacio.

<details open>
<summary><b>macOS</b></summary>

1. Descarga el `.zip` de la [última versión](https://github.com/PauAlonsoRacero/andromeda-lite/releases) y compáralo con `SHA256SUMS` usando `shasum -a 256`.
2. Descomprímelo y mueve **Andromeda** a **Aplicaciones**.
3. Ábrela. La app aún no está firmada, así que macOS la bloqueará la primera vez. Ve a **Ajustes del Sistema → Privacidad y seguridad** y elige **Abrir igualmente**.

</details>

<details>
<summary><b>Windows (beta)</b></summary>

1. Descarga el `.exe` de la [última versión](https://github.com/PauAlonsoRacero/andromeda-lite/releases) y compáralo con `SHA256SUMS` usando `Get-FileHash`.
2. Instala Ollama si no lo tienes y ejecuta el archivo. El instalador no incluye Ollama.
3. El instalador aún no está firmado, así que SmartScreen te avisará. Elige **Más información** y luego **Ejecutar de todas formas**.

</details>

<details>
<summary><b>Linux y desde el código</b></summary>

Necesitas Python 3.13 o 3.14, Node 22.12 o posterior y Git.

```bash
git clone https://github.com/PauAlonsoRacero/andromeda-lite.git
cd andromeda-lite
python3 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements-desktop.txt
(cd frontend && npm ci && npm run build)
python desktop.py
```

En Linux, ejecuta también `bash packaging/install-linux.sh`. Instala bubblewrap, que aísla los comandos que ejecuta el agente.

</details>

<details>
<summary><b>Docker</b></summary>

```bash
git clone https://github.com/PauAlonsoRacero/andromeda-lite.git
cd andromeda-lite
docker compose up -d --build
```

Después abre <http://localhost>. Más en [INSTALL.md](INSTALL.md).

</details>

**Comando de terminal:** ejecuta `cli/install-cli.sh`, o `cli\install-cli.ps1` en Windows, y después `andromeda doctor`.

**¿Vienes de la 1.1?** Los chats, la memoria y los ajustes se pasan solos, y antes se hace una copia.

## ⚡ Potencia de la IA

Andromeda elige uno de tus modelos instalados para cada mensaje: uno pequeño para un saludo, uno mayor para un problema difícil. Hay cuatro niveles, limitados por lo que puede ejecutar tu equipo. También puedes elegir tú el modelo. Forzar un modelo apaga la potencia automática hasta que vuelvas a *Auto*.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/chart-models-dark.png">
    <img src="docs/media/chart-models-light.png" alt="Modelos de chat de la biblioteca según su memoria: 7 hasta 8 GB, 4 de 8 a 16 GB, 8 de 16 a 30 GB y 3 de más de 30 GB" width="820">
  </picture>
</p>

**Ajustes → Configuración de LLM** muestra cuáles caben en tu equipo. Los modelos de unos 4B o menos se equivocan más con las herramientas.

## Privacidad y seguridad

- **Local por defecto.** No se envía telemetría. **Ajustes → Privacidad** muestra cada conexión que ha salido de tu equipo, por qué y a qué servidor.
- **Tú apruebas las acciones.** Por defecto, antes de sobrescribir un archivo se enseña la diferencia. Cada turno se puede deshacer.
- **Lo que viene de fuera no es de fiar.** Las páginas web, los archivos y los resultados de los conectores se tratan como datos, nunca como instrucciones.
- **Los datos no se cifran en el disco.** Usa el cifrado de disco de tu sistema. Las copias de seguridad pueden llevar contraseña.

¿Has encontrado una vulnerabilidad? Avisa en privado: [SECURITY.md](SECURITY.md).

## Límites conocidos

- La 1.2 se ha probado en Linux y Chromium. Faltan pruebas a fondo de las ventanas de macOS y Windows, y del aislamiento de comandos en esos sistemas. Los pasos de instalación aún no se han verificado en una máquina limpia.
- Las pruebas automáticas usan un modelo simulado. Los resultados dependen del modelo que instales.
- La investigación en la web, las voces locales y los archivos abiertos en las apps reales de Office necesitan más pruebas.
- La insignia «CI» cubre Linux y Windows, no macOS. Las comprobaciones de macOS van en [CI macOS](https://github.com/PauAlonsoRacero/andromeda-lite/actions/workflows/ci-macos.yml): GitHub a menudo no tiene un Mac libre para ejecutarlas y, en los suyos, más lentos, algunas pruebas aún agotan el tiempo.
- El instalador de Windows es una beta: las pruebas automáticas pasan ahí, pero se ha usado poco en equipos reales. Windows solo ofrece un aislamiento parcial, así que el agente no ejecuta comandos en él salvo que lo actives tú.
- La terminal integrada no está disponible en Windows. La extensión de VS Code es una vista previa y solo está como código fuente.
- La interfaz en catalán es una traducción automática.

## Lite y Pro

Este repositorio es **Lite**: gratis, con licencia MIT y un modelo local trabajando cada vez. **Pro** es una edición comercial aparte para varios modelos en paralelo, ajuste fino y equipos. Mira [dónde está el límite](docs/FRONTERA-LITE-PRO.md).

## Desarrollo

```bash
pip install --require-hashes -r backend/locks/dev-linux.txt   # o dev-macos.txt, dev-windows.txt
andromeda test fast                                           # solo las pruebas que afecta tu cambio
andromeda test full                                           # todo, navegador incluido
```

El [índice de la documentación](docs/README.md) reúne todas las guías, y [docs/architecture.md](docs/architecture.md) es el recorrido corto por el código (en inglés). Lee [CONTRIBUTING.md](CONTRIBUTING.md) antes de abrir una pull request y sigue el [código de conducta](CODE_OF_CONDUCT.md). Para errores y preguntas, abre una [incidencia](https://github.com/PauAlonsoRacero/andromeda-lite/issues).

## Licencia

[MIT](LICENSE). Las licencias de terceros están en [NOTICE](NOTICE) y [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

<div align="center">

Hecho por [Pau Alonso](https://github.com/PauAlonsoRacero)

<sub>Andromeda es un proyecto independiente, sin afiliación ni respaldo de los productos a los que se conecta.</sub>

</div>
