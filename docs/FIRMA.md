# Firma y notarización (F82) — estado y cómo activarlas

**Estado en 1.2.0: los binarios NO están firmados.** No hay certificados, así que `release.yml` publica sin firmar y lo
dice en las notas de la release. Nada se simula. Los pasos de firma ya están en el flujo, **desactivados hasta que existan
los secretos** del repositorio (Settings → Secrets and variables → Actions). **Nunca se han ejecutado en un runner real.**

## Windows
Opciones (según la documentación de Microsoft; precios y requisitos a verificar antes de decidir):
1. **SignPath Foundation** (firma OV gratuita para código abierto; Andromeda es MIT y público). *Requisitos de admisión sin comprobar.* Si la aceptan, sustituir el paso «Firmar instalador» por la acción de SignPath.
2. **Certificado OV** (150–300 USD/año, clave en HSM o token: el `.pfx` descargable ya no es la norma, así que el paso actual sólo vale para un certificado exportable).
3. **MSIX en Microsoft Store** (gratis; Microsoft lo vuelve a firmar).
Ninguna opción da confianza inmediata en SmartScreen: se acumula con el tiempo y con el mismo editor.

Secretos que usa el paso actual: `WIN_CERT_PFX_BASE64` (el `.pfx` en base64) y `WIN_CERT_PASSWORD`.

## macOS
Requiere una cuenta del Apple Developer Program (de pago anual; **no comprobé el precio**). Sólo el titular puede generar el certificado *Developer ID Application*.
Secretos: `MACOS_CERT_P12_BASE64`, `MACOS_CERT_PASSWORD`, `MACOS_SIGN_IDENTITY` (p. ej. `Developer ID Application: Nombre (TEAMID)`), `APPLE_ID`, `APPLE_TEAM_ID`, `APPLE_APP_PASSWORD` (contraseña específica de app).
El paso firma primero los `.so`/`.dylib` anidados de PyInstaller, luego la `.app` con *hardened runtime* y `packaging/macos.entitlements`, notariza con `notarytool --wait` y grapa con `stapler`. Después se empaqueta con `ditto` (no `zip -y`).
**Probable que haya que ajustar** los *entitlements* o la firma de algún binario anidado la primera vez: es el punto más frágil. No se entrega `.dmg` todavía.

## Qué hace el usuario mientras no haya firma
- Windows: «Más información → Ejecutar de todas formas» en SmartScreen.
- macOS: ábrela una vez y ve a Ajustes del Sistema → Privacidad y seguridad → Abrir igualmente (o `xattr -dr com.apple.quarantine Andromeda.app`).
- Verificar la descarga con `SHA256SUMS` (se publica con cada release).
