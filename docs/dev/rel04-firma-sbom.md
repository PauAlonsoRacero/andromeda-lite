# REL-04 · REL-05 · Firma, notarización, SBOM y actualizaciones (18-nov-2026)

## Qué hace el flujo de release (`.github/workflows/release.yml`)
1. `test` en Linux, macOS y Windows (cada uno deja una evidencia `tests-<so>.json` con el commit, solo si termina en verde).
2. `build-windows` / `build-macos`: construyen; **firman solo si hay secretos**; si no, escriben `signing-*.txt = unsigned` y nada se simula. macOS verifica además con `codesign --verify`, `stapler validate` y `spctl --assess`; Windows con `signtool verify /pa`.
3. `publish`: reúne binarios → SBOM CycloneDX de Python (de los locks con hashes) y del frontend (`npm sbom` del lockfile) → `release-status.json` (qué está firmado, vía `scripts/release_artifacts.py status`) → `SHA256SUMS` → firma Ed25519 de `SHA256SUMS` (`scripts/sign_release.py sign`, solo con el secreto) → **verificación** (`release_artifacts.py verify`: hashes, estado, SBOM, firma con la clave de la app) → puerta de lanzamiento (REL-02) → publicar.

## Lo que tiene que hacer el propietario (no se puede hacer desde el código)
| Qué | Cómo | Dónde acaba |
|---|---|---|
| Clave de firma de actualizaciones | `python scripts/sign_release.py keygen --out /ruta/fuera/del/repo/clave.b64` (se niega a escribir dentro del repo) | privada → secreto `ANDROMEDA_UPDATE_SIGNING_KEY`, y se borra del disco; pública → `backend/app/core/update_keys.json` (`{"keys": ["<base64>"]}`) |
| macOS | Cuenta Apple Developer; certificado *Developer ID Application* | secretos `MACOS_CERT_P12_BASE64`, `MACOS_CERT_PASSWORD`, `MACOS_SIGN_IDENTITY`, `APPLE_ID`, `APPLE_TEAM_ID`, `APPLE_APP_PASSWORD` |
| Windows | Certificado de firma de código (o SignPath, ver `docs/FIRMA.md`) | secretos `WIN_CERT_PFX_BASE64`, `WIN_CERT_PASSWORD` |
| Primera release sin credenciales | La 1.2.0 ya lleva exenciones de `firmados` y `ollama` en `docs/releases/waivers.json` (con responsable, caducidad y condición de retirada); aparecen en las notas | `docs/dev/rel02-puerta.md`, `docs/releases/README-waivers.md` y `docs/releases/CHECKLIST-primera-release.md` (pasos manuales) |

Ninguna credencial está en el repositorio (prueba: `tests/test_v10_rel04_firma_sbom.py`). Rotar la clave: añadir la nueva pública **junto a** la antigua, publicar, y retirar la antigua cuando no queden releases firmadas con ella soportadas.

## REL-05 · Cómo decide la app
`GET /api/updates/check` (solo lectura, nunca instala): repositorio canónico `PauAlonsoRacero/andromeda-lite` (otro solo con `ANDROMEDA_ENVIRONMENT=development`); descarga `SHA256SUMS`, `SHA256SUMS.sig` y `release-status.json`; estados de autoría `verified` / `unsigned` / `invalid` / `no_key`. Solo con `verified` los hashes se marcan de confianza y el estado de firma de los instaladores se toma de `release-status.json` **cubierto por esa firma**; con `invalid` no se ofrece ninguna descarga. Las notas se sanean (sin HTML, imágenes ni enlaces no https). Sin conexión, sin ruido. Pruebas con releases simuladas firmada y manipulada: `tests/test_v10_rel05_actualizaciones.py`.

## Sin probar
Firma y notarización reales en macOS, `signtool` en Windows, `spctl`, el job `publish` en un runner de GitHub, `npm sbom` tras `npm ci` en el runner (probado aquí con `--package-lock-only`), instalador pasando SmartScreen/Gatekeeper. No hay SBOM de las dependencias del sistema ni de Ollama (que se descarga con versión y hash fijados en `packaging/ollama.lock.json`).
