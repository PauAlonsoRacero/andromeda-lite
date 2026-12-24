# ADR · CORE-09: copias de seguridad en streaming y cifradas (12-nov-2026)

Estado: **decidido**. El diseño se escribió antes de implementarlo.

## Streaming
- **Al crear la copia:** los archivos de skills y proyectos se copian al .zip por trozos de 1 MiB, calculando el sha256 a la vez. El manifiesto se escribe al final.
- **Al verificar y restaurar:** se calcula el hash por trozos y los archivos se escriben con `copyfileobj`. El escáner lee como mucho lo que revisa (512 KB).
- Antes, un proyecto de 200 MB se cargaba entero en memoria al crear la copia y otra vez al restaurarla.

## Cifrado opcional con contraseña
No hay criptografía propia: son primitivas revisadas de `cryptography`, que ya se empaqueta en el escritorio, y una construcción publicada.
- **KDF:** scrypt (n = 2^15, r = 8, p = 1, 32 bytes) con sal aleatoria de 16 bytes por copia.
- **AEAD:** AES-256-GCM en modo STREAM (Hoang–Reyhanitabar–Rogaway–Vizár 2015, el mismo de age y Tink).
  - Trozos de 1 MiB.
  - Nonce de 12 bytes: prefijo aleatorio de 7, contador de 4 y una marca de último trozo.
  - Detecta trozos cambiados, reordenados, añadidos, quitados o un archivo cortado.
- **Cabecera:** formato, parámetros, sal y prefijo. Va como datos asociados de cada trozo: tocarla invalida la copia.
- **Archivo:** `andromeda-backup-…zip.enc`. El .zip en claro es un temporal 0600 que se borra siempre, también si falla algo.
- **Restaurar:** se descifra y autentica en un temporal 0600 que se borra siempre; después se verifica el manifiesto y solo entonces se escribe nada.
  - Contraseña errónea: falla en el primer trozo, sin tocar datos.
- **Contraseña:** mínimo 8 caracteres. No se guarda en ningún sitio; si se pierde, la copia no se puede abrir (la interfaz lo avisa).

## Límites coherentes con SEC-05
- Subida: `BACKUP_UPLOAD` (600 MB).
- Descomprimido: `MAX_TOTAL` 2 GB y `MAX_MEMBER` 512 MB.
- Proyectos: `LIMITE_PROYECTOS` 200 MB.
- Si una copia creada aquí pasa del límite de subida, se avisa de que hay que restaurarla desde la lista local.

## Restauración
- Vista previa con escaneo de skills y proyectos (SEC-10).
- Aviso de lo que no se incluye (`EXCLUIDO`: claves, workspace, modelos).
- Las skills peligrosas se restauran en cuarentena.

## No probado
Rendimiento de scrypt y AES en un Mac real, y copias de varios GB.
