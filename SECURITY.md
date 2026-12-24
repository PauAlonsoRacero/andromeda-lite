# Security Policy

## Qué sale de tu máquina

Andromeda funciona sin conexión. Si activas la búsqueda web, la consulta (solo ese texto) se envía al proveedor que elijas en Ajustes. Si abres una página con `fetch_url`, se descarga desde tu equipo. La comprobación de actualizaciones y la descarga de modelos usan la red solo cuando las lanzas o las activas; eso incluye el modelo de embeddings de la memoria, que no se descarga sin tu permiso (botón «Descargar modelo» o el ajuste «Descargar el modelo de memoria automáticamente», apagado de serie). El modo "Sin red" las apaga todas. Arranque de Ollama: el servidor de Andromeda nunca lo arranca; la app de escritorio lanza `ollama serve` (proceso local, sin red) solo si el ajuste «Arrancar Ollama al abrir Andromeda» está activado, que lo está de serie y se puede apagar.

Detalle: por defecto la búsqueda usa DuckDuckGo y Wikipedia; solo si configuras
tu propia instancia de SearXNG (Ajustes o `ANDROMEDA_SEARXNG_URL`) se consulta
esa. No hay instancias públicas de terceros fijadas en el código. La API local
escucha en `127.0.0.1` y rechaza clientes que no sean de esta máquina; exige un
token de sesión para todo método con efectos.

## Reporting a vulnerability

Please **do not open a public issue** for a security problem.

- **Channel:** GitHub *private vulnerability reporting* — in the repository go to
  **Security → Report a vulnerability**
  (<https://github.com/PauAlonsoRacero/andromeda-lite/security/advisories/new>).
- **Email:** there is no security mailbox yet, and none is invented here. Until the maintainer
  publishes one, use the channel above (see "Pending (maintainer)").

You will get an acknowledgement within **7 days** and, for confirmed issues, a
fix or mitigation plan within **30 days**. Credit in the changelog if you want it.
These times are a goal of a one-person project, not a contract.

## Supported versions

Security fixes go to the latest minor release only (currently the <!-- version:series -->1.2.x<!-- /version --> line);
older releases are not patched. The series is generated from the `VERSION` file by `scripts/sync_version.py`; a test fails if this line disagrees with it.

## Update authenticity

The in-app update check only reads the public releases of this repository. `SHA256SUMS` is signed (Ed25519, `SHA256SUMS.sig`);
the public key ships inside the app. A hash from the same release proves integrity, **not** authorship, so without a valid signature the app
says so and offers no download. **Until the maintainer generates the production key (see below) no release is signed and the app reports that
authorship cannot be verified.** Windows and macOS installers are not signed or notarised either until certificates exist (`docs/FIRMA.md`).

## Scope notes

- The optional login gate protects the API surface, not the SQLite files on
  disk — protect your user account / disk encryption as usual.
- The code sandbox executes snippets locally with hard timeouts; treat it as
  "run code on my machine", because that is exactly what it does.

## Pending (maintainer)

Step by step (exact menus and secret names, no values): [docs/releases/CHECKLIST-primera-release.md](docs/releases/CHECKLIST-primera-release.md).

- Enable *private vulnerability reporting* in the repository settings (the channel above does not work until it is on) and, if wanted, publish a security email here.
- Generate the update-signing key (`python scripts/sign_release.py keygen`), store the private key as the `ANDROMEDA_UPDATE_SIGNING_KEY` repository secret and add the public key to `backend/app/core/update_keys.json`.
- Obtain Apple and Windows signing credentials (`docs/FIRMA.md`).

## Modelo de aislamiento de artefactos (P29 · S23/S24)

Todo lo que genera el modelo (HTML, SVG, documentos convertidos) es **no confiable**.
- `/api/files/view/…` y `/api/files/raw` (tipos activos: html, htm, xhtml, svg, xml) se sirven con `Content-Security-Policy: sandbox …` **sin `allow-same-origin`**: el documento tiene un origen opaco, no comparte `localStorage`/cookies con la app y no puede leer respuestas de la API.
- Por defecto, **sin scripts** (`sandbox` vacío). Con «Permitir scripts» (`?scripts=1`): `allow-scripts` y nada más (sin formularios, modales ni ventanas emergentes), con `connect-src 'none'`, `form-action 'none'`, `worker-src 'none'`, `base-uri 'none'` y `frame-ancestors 'self'`.
- `X-Content-Type-Options: nosniff` en `/raw`; descargas con `Content-Disposition` RFC 6266 (`filename*=UTF-8''…`).
- La interfaz incrusta el visor con `<iframe sandbox="allow-scripts">` (o `sandbox=""` sin scripts).
- Las escrituras a la API exigen además el token de sesión en cabecera (S2), que el artefacto no puede leer.
- **Decisión** sobre el segundo puerto que proponía el maestro (P29.3): el origen opaco del `sandbox` ya separa almacenamiento y cookies; un segundo puerto añadiría superficie sin ganar aislamiento. Se revisará si algún navegador embebido no respetara la CSP `sandbox`.
- Prueba: `tests/test_p29_artefacto_aislado_chromium.py` (Chromium real): `fetch`, XHR, `sendBeacon`, `WebSocket`, `localStorage`, `window.open` y navegar la ventana principal fallan; la API no recibe ninguna petición. **No probado en WKWebView (macOS) ni WebView2 (Windows).**


## Claves de los conectores (SEC-03)

- Las claves que escribes en Conectores se guardan en el llavero del sistema (o en `mcp_secrets.json` con permisos 0600 si no hay llavero) y se resuelven siempre por la misma función (`secrets_store.resolve_secret`).
- Orden: primero lo que guardaste en Conectores; si no hay nada guardado, la variable de entorno del mismo nombre. Así una variable antigua de tu terminal no tapa la clave que acabas de escribir.
- Una clave nunca se escribe en la línea de comandos del conector: viaja solo en el entorno del proceso que la declara.
- **Fuera de ese almacén:** los conectores remotos que inician sesión por OAuth con `mcp-remote` guardan sus tokens en `~/.mcp-auth`. Andromeda no los gestiona ni los borra; si dejas de usar un conector así, elimina su carpeta de `~/.mcp-auth` y revoca el acceso en el proveedor.
