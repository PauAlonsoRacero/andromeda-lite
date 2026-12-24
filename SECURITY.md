# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for a security problem. Use GitHub's private form instead:
[**Security → Report a vulnerability**](https://github.com/PauAlonsoRacero/andromeda-lite/security/advisories/new).

Include the version, your operating system, the steps to reproduce it and what an attacker could do.

You will get an acknowledgement within **7 days** and, for confirmed issues, a fix or a mitigation plan within **30 days**.
This is a one-person project, so these times are a goal and not a contract. You can be credited in the changelog if you want.

## Supported versions

| Version | Security fixes |
|---|---|
| <!-- version:series -->1.2.x<!-- /version --> | Yes |
| Older | No |

## What leaves your computer

Andromeda works offline. The network is used only for these actions, and *No network* mode blocks them all:

- **Web search**, if you turn it on: only the query is sent, to DuckDuckGo and Wikipedia or to your own SearXNG instance.
- **Opening a page** with `fetch_url`, downloaded from your computer.
- **Remote connectors** that you enable.
- **Model downloads and the update check**, when you start or enable them. The memory model is not downloaded without your permission.

The local API listens on `127.0.0.1`, rejects clients from other machines and needs a session token for every action that changes something.

## Limits to know about

- **Data is not encrypted on disk.** The optional login protects the API, not the SQLite files. Use your system's disk encryption.
- **Code runs on your machine.** Command isolation depends on the system and is not a virtual machine. On Windows it is only partial, so the agent does not run commands there unless you turn that on. See the [threat model](docs/arquitectura/README.md) (Spanish).
- **Generated content is untrusted.** HTML, SVG and converted documents are shown in a sandbox with an opaque origin and, by default, without scripts.
- **Installers are not signed or notarised yet** ([details](docs/FIRMA.md), Spanish).

## Update authenticity

The update check only reads the public releases of this repository. The app can verify an Ed25519 signature of `SHA256SUMS`. A hash from the same release proves integrity, **not** authorship, so without a valid signature the app says so and offers no download.

## Pending (maintainer)

- Create the update-signing key. Until then no release is signed, and the app reports that authorship cannot be verified.
- Obtain Apple and Windows signing certificates.

The steps are in the [release checklist](docs/releases/CHECKLIST-primera-release.md) (Spanish).

---

## Detalle en español

### Qué sale de tu máquina

Andromeda funciona sin conexión. Si activas la búsqueda web, la consulta (solo ese texto) se envía al proveedor que elijas en Ajustes. Si abres una página con `fetch_url`, se descarga desde tu equipo. La comprobación de actualizaciones y la descarga de modelos usan la red solo cuando las lanzas o las activas; eso incluye el modelo de embeddings de la memoria, que no se descarga sin tu permiso (botón «Descargar modelo» o el ajuste «Descargar el modelo de memoria automáticamente», apagado de serie). El modo "Sin red" las apaga todas. Arranque de Ollama: el servidor de Andromeda nunca lo arranca; la app de escritorio lanza `ollama serve` (proceso local, sin red) solo si el ajuste «Arrancar Ollama al abrir Andromeda» está activado, que lo está de serie y se puede apagar.

Detalle: por defecto la búsqueda usa DuckDuckGo y Wikipedia; solo si configuras
tu propia instancia de SearXNG (Ajustes o `ANDROMEDA_SEARXNG_URL`) se consulta
esa. No hay instancias públicas de terceros fijadas en el código. La API local
escucha en `127.0.0.1` y rechaza clientes que no sean de esta máquina; exige un
token de sesión para todo método con efectos.

### Aislamiento de los artefactos

Todo lo que genera el modelo (HTML, SVG, documentos convertidos) es **no confiable**.
- `/api/files/view/…` y `/api/files/raw` (tipos activos: html, htm, xhtml, svg, xml) se sirven con `Content-Security-Policy: sandbox …` **sin `allow-same-origin`**: el documento tiene un origen opaco, no comparte `localStorage`/cookies con la app y no puede leer respuestas de la API.
- Por defecto, **sin scripts** (`sandbox` vacío). Con «Permitir scripts» (`?scripts=1`): `allow-scripts` y nada más (sin formularios, modales ni ventanas emergentes), con `connect-src 'none'`, `form-action 'none'`, `worker-src 'none'`, `base-uri 'none'` y `frame-ancestors 'self'`.
- `X-Content-Type-Options: nosniff` en `/raw`; descargas con `Content-Disposition` RFC 6266 (`filename*=UTF-8''…`).
- La interfaz incrusta el visor con `<iframe sandbox="allow-scripts">` (o `sandbox=""` sin scripts).
- Las escrituras a la API exigen además el token de sesión en cabecera, que el artefacto no puede leer.
- **Por qué no hay un segundo puerto:** el origen opaco del `sandbox` ya separa almacenamiento y cookies; un segundo puerto añadiría superficie sin ganar aislamiento. Se revisará si algún navegador embebido no respetara la CSP `sandbox`.
- Prueba: `tests/test_p29_artefacto_aislado_chromium.py` (Chromium real): `fetch`, XHR, `sendBeacon`, `WebSocket`, `localStorage`, `window.open` y navegar la ventana principal fallan; la API no recibe ninguna petición. **No probado en WKWebView (macOS) ni WebView2 (Windows).**


### Claves de los conectores

- Las claves que escribes en Conectores se guardan en el llavero del sistema (o en `mcp_secrets.json` con permisos 0600 si no hay llavero) y se resuelven siempre por la misma función (`secrets_store.resolve_secret`).
- Orden: primero lo que guardaste en Conectores; si no hay nada guardado, la variable de entorno del mismo nombre. Así una variable antigua de tu terminal no tapa la clave que acabas de escribir.
- Una clave nunca se escribe en la línea de comandos del conector: viaja solo en el entorno del proceso que la declara.
- **Fuera de ese almacén:** los conectores remotos que inician sesión por OAuth con `mcp-remote` guardan sus tokens en `~/.mcp-auth`. Andromeda no los gestiona ni los borra; si dejas de usar un conector así, elimina su carpeta de `~/.mcp-auth` y revoca el acceso en el proveedor.
