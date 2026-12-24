# Empaquetado de Andromeda

Scripts para construir Andromeda en cada plataforma. **Cada binario se construye
en su propio sistema operativo** (no se puede compilar un .app de macOS en
Windows, ni viceversa).

Antes de cualquier script: ten Python 3.11+ y Node 18+ instalados.

## macOS → `Andromeda.app`
```bash
bash packaging/build_macos.sh
```
Resultado en `dist/Andromeda.app`. Para distribuirla fuera de tu Mac hay que
firmarla y notarizarla con un Apple Developer ID (instrucciones al final del script).

## Windows 11 → instalador `.exe`
```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
```
Esto genera `dist\Andromeda\` (la app empaquetada). Para el **instalador único que
también instala Ollama**:

1. Instala [Inno Setup](https://jrsoftware.org/isinfo.php).
2. Descarga `OllamaSetup.exe` desde https://ollama.com/download/windows y ponlo
   en `packaging\redist\OllamaSetup.exe`.
3. Compila el instalador:
   ```powershell
   iscc packaging\installer.iss
   ```
   Resultado: `packaging\Output\Andromeda-Setup.exe` — un único ejecutable que
   instala Andromeda y Ollama (si falta) desde cero.

> Node y `uv` (para herramientas MCP) son opcionales y solo se necesitan si el
> usuario activa MCPs. El instalador no los incluye por defecto para no inflarlo;
> Andromeda avisa dentro de la app si faltan.

## Linux → dependencias del sistema (bubblewrap)

`bash packaging/install-linux.sh` instala `bubblewrap` con el gestor de tu distribución (apt, dnf, pacman, zypper, apk) y ejecuta `andromeda doctor`.
Es lo que aísla `run_command`; sin él, los comandos (apagados por defecto) corren con tus permisos. Úsalo también como paso posterior a instalar el AppImage o el .deb.
`--dry-run` solo enseña el comando.

## Linux → `Andromeda.AppImage`
```bash
# Dependencias del sistema (Debian/Ubuntu):
sudo apt install python3-gi gir1.2-webkit2-4.1 libgirepository1.0-dev
bash packaging/build_linux.sh
```
Genera `dist/Andromeda/`. Para un AppImage portable, usa
[appimagetool](https://github.com/AppImage/AppImageKit) sobre esa carpeta.

## Nota sobre dependencias

Andromeda necesita **Ollama** para la inferencia local. En Windows el instalador
puede incluirlo; en macOS/Linux pídele al usuario instalarlo desde
https://ollama.com (es un paso de un clic) o añádelo al script de build.

## Dependencias fijadas del build (3 dic 2026)

- **Python**: todo sale de `backend/locks/*.txt` con `--require-hashes` (Windows, macOS, Linux). pyobjc de macOS ya va en
  `backend/locks/desktop-macos.txt` (12.2.2), ya no se instala aparte.
- **onnxruntime en macOS** (dictado local): fuera del lock porque el resolvedor apunta a macOS 13. Se instala con
  `packaging/onnxruntime-macos.txt` (1.23.2 y sus dependencias, con hashes, `--no-deps --require-hashes`). Es opcional:
  si falla, `build_macos_app.command` avisa y `build_desktop.spec` empaqueta sin voz local (los `collect_all` de voz van en
  `try/except`). Para otra versión, regenera el fichero con `uv pip compile --generate-hashes` (instrucción en su cabecera).
- **Ollama en Windows**: `packaging/ollama.lock.json` fija versión, URL y SHA-256. `scripts/fetch_redist.py` descarga y
  verifica; `build_windows.ps1` lo llama solo. Para cambiar de versión: edita `version`/`url` y ejecuta
  `python scripts/pin_redist_hash.py packaging/ollama.lock.json` (necesita red; escribe el hash) o `--check` para comprobar.
  El hash actual se calculó desde la URL oficial el 3 dic 2026 (confianza en el primer uso): contrástalo con la release
  del proveedor antes de publicar. No se ha cambiado la versión de Ollama.

## Firma y SBOM: pasos exactos y lo que NO se hace solo

Nada de esto se ejecuta automáticamente en los scripts de build, salvo lo indicado. Todo está **sin probar en un runner ni
en máquinas reales** (ver `docs/FIRMA.md`, `docs/dev/rel04-firma-sbom.md`).

**macOS**
1. Necesitas un Apple Developer ID. Exporta `CODESIGN_IDENTITY="Developer ID Application: NOMBRE (TEAMID)"` y ejecuta
   `bash build_macos_app.command`. Con la variable, el spec pasa `packaging/macos.entitlements` a PyInstaller y el script
   vuelve a firmar el `.app` con `codesign --deep --force --options runtime --timestamp --entitlements packaging/macos.entitlements`.
   Sin variable, no se firma y el build no falla.
2. Notarizar (NO automático): `ditto -c -k --keepParent dist/Andromeda.app Andromeda.zip`, luego
   `xcrun notarytool submit Andromeda.zip --apple-id ... --team-id ... --password <app-specific> --wait`, y
   `xcrun stapler staple dist/Andromeda.app`.
3. El entitlement `audio-input` y `NSMicrophoneUsageDescription` (spec) son necesarios para el dictado; no probado en un Mac firmado.

**Windows**
1. Compila con `build_windows.ps1` (genera `dist\Andromeda\` y, con Inno Setup, el instalador).
2. Firma (NO automática): `signtool sign /fd SHA256 /tr <url-timestamp> /td SHA256 /f <cert.pfx> /p <clave> dist\Andromeda\Andromeda.exe`
   y lo mismo con el instalador `Andromeda-Setup.exe`. Sin certificado, SmartScreen avisará.

**SBOM y firma de la release**
1. SBOM (NO lo generan los scripts de build; lo hace `release.yml`): Python con `cyclonedx-py requirements backend/locks/desktop-<so>.txt`
   y frontend con `npm sbom --sbom-format cyclonedx` en `frontend/`.
2. `SHA256SUMS` y su firma Ed25519 (`scripts/sign_release.py`) solo se producen en el job `publish` si existe el secreto de firma;
   sin él se publica sin `SHA256SUMS.sig` (exención `firmados` en `docs/releases/waivers.json`).
3. Imagen Docker y `desktop-linux`: sin SBOM ni firma.

### macOS arm64 Lite

El bundle ligero conserva el chat local, la edición de artefactos, la extracción de texto PDF y los formatos Office. El complemento añade el dictado local, el catálogo ampliado, las tablas PDF y el renderizado de PDF.

Para generar el complemento a partir del entorno de build con las dependencias Desktop instaladas:

```bash
.venv-build/bin/python packaging/build_macos_extras.py dist/Andromeda-Extras-macOS-arm64.zip
```

Genera el ZIP antes de ejecutar PyInstaller. El script escribe el manifiesto que el bundle usa para validar la arquitectura y la suma SHA-256. Distribuye el ZIP aparte del DMG.

Para instalar un complemento que ya descargaste, cierra Andromeda y ejecuta el binario del bundle con la ruta al ZIP:

```bash
"/Applications/Andromeda.app/Contents/MacOS/Andromeda" --install-extras "$HOME/Downloads/Andromeda-Extras-macOS-arm64.zip"
```

Abre Andromeda de nuevo para cargar el complemento. `ANDROMEDA_SLIM_MAC=0` genera la variante con las dependencias incluidas.
