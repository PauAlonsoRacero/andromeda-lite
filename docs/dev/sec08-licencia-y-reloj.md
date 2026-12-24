# SEC-08 · Licencia sin conexión y manipulación del reloj: límites (12-nov-2026)

## Cómo se valida
`cloud/client.verify_local_license()`:
- Comprueba la firma RS256 con la clave pública empaquetada (`license_public.pem`) y el emisor `andromeda-cloud`.
- Exige `exp` e `iat`, sin margen.
- Sin red, la licencia guardada sigue valiendo hasta su `exp`.

## El problema
`exp` se compara con el reloj del equipo, que el usuario controla. Retrasar el reloj alargaría una licencia caducada.

## Defensa aplicada (SEC-08 paso 7)
- **Marca de agua** (`cloud_clock.json`, 0600, escritura atómica): guarda el instante más alto visto al validar. Si el reloj está más de 24 h por detrás de la marca, la licencia no vale hasta sincronizar con la nube. Las 24 h dejan margen para un cambio de zona horaria o un ajuste de NTP.
- **`iat` en el futuro:** si la licencia dice haberse emitido más de 5 minutos en el futuro, no vale.
- **Fallo seguro:** si la licencia no vale, el plan efectivo es `free`. Lite funciona entero sin cuenta; solo cambian las funciones Pro.

## Límites que se aceptan (documentados, no resueltos)
- Quien borre `cloud_clock.json` y retrase el reloj antes de la primera validación sí puede alargar una licencia caducada hasta que vuelva a haber red. Para evitarlo de verdad haría falta un servidor de tiempo de confianza o atestación del sistema, y eso no cabe en una app local sin conexión.
- Quien modifique el binario puede saltarse cualquier comprobación local. La licencia protege el uso honrado, no impide la piratería.
- El plan real lo decide siempre la nube al sincronizar (`sync_license`).
