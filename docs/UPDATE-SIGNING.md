# Firma de actualizaciones (pasos para quien mantiene el proyecto)

Estado: `backend/app/core/update_keys.json` está vacío (`{"keys": []}`). Sin clave, `/api/updates/check` devuelve
`authenticity: "no_key"`, `verified: false`, `unverified: true`, `install_requires_confirmation: true` y cada instalador
con `hash_trusted: false` y `confirm_required: true`. La UI debe mostrar «sin verificar» y no ofrecer instalar sin confirmación.
Andromeda nunca se instala sola. No hay ninguna clave inventada en el repositorio.

## Pasos
1. Genera el par FUERA del repo:
   `python scripts/gen_update_key.py --out ~/secretos/andromeda-update.key`
   (crea el fichero con permisos 0600, no sobrescribe y se niega a escribir dentro del repo).
2. Copia la privada al secreto `ANDROMEDA_UPDATE_SIGNING_KEY` del CI (`scripts/sign_release.py sign` la lee de esa variable) y
   borra el fichero del disco o guárdalo en un gestor de secretos. Quien la tenga puede publicar actualizaciones en tu nombre.
3. Pega la pública que imprime el script en `backend/app/core/update_keys.json`: `{"keys": ["<pública>"]}` y publica una versión de Andromeda que la incluya.
4. En cada release, firma `SHA256SUMS` (`SHA256SUMS.sig`) y asegúrate de que `release-status.json` está en `SHA256SUMS`
   y contiene `"tag": "vX.Y.Z"` igual al tag de la release.

## Anti-rollback
La firma de `SHA256SUMS` solo prueba autoría de esos archivos. Para ligarla a la versión, `release-status.json` (cubierto por las sumas firmadas)
debe declarar `tag`. `core/update_verify.bind_release` exige: tag firmado == tag de la release ofrecida (si no, `invalid`) y versión >= instalada
(si no, `invalid`/rollback). Sin `tag` firmado el estado es `unbound` (no de confianza). Las releases anteriores a este cambio quedarán `unbound`.

## Rotación / compromiso
`update_keys.json` admite varias claves: añade la nueva, publica, y retira la antigua en una versión posterior. Si la privada se filtra,
retírala de inmediato y distribúyela por un canal distinto de las actualizaciones.
