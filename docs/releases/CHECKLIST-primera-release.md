# Checklist de la primera release (1.2.0): pasos que solo puede hacer el propietario

Nada de esto puede hacerlo el código ni un asistente: son ajustes de tu cuenta de GitHub y secretos que solo tú posees. **No escribas ningún valor en issues, chats ni commits**: los secretos se pegan solo en el formulario de GitHub Actions.

Las exenciones `W-1.2.0-firmados` y `W-1.2.0-ollama` ([README-waivers.md](README-waivers.md)) permiten publicar la 1.2.0 **sin** los pasos 2 a 4. El paso 1 sí conviene hacerlo antes, porque `SECURITY.md` manda a la gente a ese canal.

## 1. Activar el reporte privado de vulnerabilidades (obligatorio para que `SECURITY.md` sea verdad)
1. En GitHub abre el repositorio `PauAlonsoRacero/andromeda-lite` → pestaña **Settings**.
2. Barra lateral → sección **Security** → **Advanced Security** (en algunas interfaces se llama **Code security**).
3. Busca **Private vulnerability reporting** y pulsa **Enable**.
4. Comprueba: pestaña **Security** → debe aparecer el botón **Report a vulnerability**. Abre `https://github.com/PauAlonsoRacero/andromeda-lite/security/advisories/new` en una ventana privada para ver que funciona.
5. Opcional: si publicas un correo de seguridad, añádelo a `SECURITY.md`.

## 2. Clave que firma `SHA256SUMS` (para que la app pueda verificar la autoría)
1. En tu equipo, **fuera del repositorio**: `python scripts/sign_release.py keygen --out ~/andromeda-clave-privada.b64`. Imprime la clave **pública**.
2. En GitHub: **Settings → Secrets and variables → Actions → New repository secret**. Nombre: `ANDROMEDA_UPDATE_SIGNING_KEY`. Valor: el contenido del archivo `~/andromeda-clave-privada.b64` (una sola línea). **Add secret**.
3. Borra el archivo del disco (guarda antes una copia cifrada en un gestor de contraseñas: sin ella no podrás firmar ni rotar).
4. Pega la clave pública en `backend/app/core/update_keys.json` con la forma `{"keys": ["<clave pública>"]}` y haz commit **antes** de etiquetar.

## 3. Windows (opcional para la 1.2.0)
Necesitas un certificado de firma de código exportable (`.pfx`); si no lo tienes, mira las opciones de [docs/FIRMA.md](../FIRMA.md). En **Settings → Secrets and variables → Actions → New repository secret** crea:
- `WIN_CERT_PFX_BASE64`: el `.pfx` en base64 (PowerShell: `[Convert]::ToBase64String([IO.File]::ReadAllBytes("cert.pfx"))`; Linux/macOS: `base64 -w0 cert.pfx`, en macOS `base64 -i cert.pfx`).
- `WIN_CERT_PASSWORD`: la contraseña del `.pfx`.

## 4. macOS (opcional para la 1.2.0)
Requiere una cuenta del Apple Developer Program y un certificado *Developer ID Application* (solo el titular lo genera). Crea estos secretos de repositorio:
- `MACOS_CERT_P12_BASE64` (el `.p12` en base64), `MACOS_CERT_PASSWORD` (su contraseña) y `MACOS_SIGN_IDENTITY` (p. ej. `Developer ID Application: Nombre (TEAMID)`).
- `APPLE_ID` (tu Apple ID), `APPLE_TEAM_ID` (el identificador de equipo) y `APPLE_APP_PASSWORD` (contraseña específica de app, creada en appleid.apple.com → Inicio de sesión y seguridad → Contraseñas de apps).

## 5. Antes de etiquetar
1. `VERSION` dice `1.2.0` y `python scripts/sync_version.py` no cambia nada.
2. `python scripts/release_gate.py --verify-waivers` termina en 0 (las exenciones caducan el 2027-03-31).
3. La rama está en verde en CI y el commit está subido.
4. `git tag v1.2.0 && git push origin v1.2.0` (o **Actions → Release → Run workflow**).

## 6. Después de publicar
1. En la release, las notas deben listar «Condiciones de lanzamiento no cumplidas del todo» con las exenciones usadas, y avisar de qué instaladores no están firmados.
2. Descarga `release-gate-report.json` (adjunto) y comprueba que `firmados` y `ollama` figuran como `waived` con su responsable y su caducidad.
3. A medida que completes los pasos 2 a 4, retira la exención correspondiente (ver el procedimiento de [README-waivers.md](README-waivers.md)).

**Sin probar por quien escribió esto:** nada de lo anterior se ha ejecutado en GitHub (ni los ajustes ni un runner real); los nombres de menús pueden variar un poco según la interfaz de GitHub del momento.
