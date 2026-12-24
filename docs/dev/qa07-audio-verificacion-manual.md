# QA-07 · Recursos audiovisuales — verificación

## Qué se prueba solo (CI)
`scripts/qa07_audio_audit.py` (la usa `tests/test_v10_qa07_audio.py`) lee los WAV reales:

- existen, decodifican (PCM 16 bits mono, frecuencia del manifiesto) y la duración medida coincide con `duration_ms`;
- `license`, `author` y `origin` declarados en cada entrada;
- silencio: ningún archivo mudo, ≤ 120 ms de silencio inicial, ≤ 1,5 s de cola, sin recorte ni chasquido final;
- niveles: el pico medido respeta el escalón T1/T2/T3 del manifiesto (±0,3 dB) y la mediana RMS decrece T1 > T2 > T3;
- simultaneidad: se calcula el peor solape que admite el motor (3 voces con el hueco mínimo de 120 ms, volumen 100 %).
  **Hallazgo:** sin limitador ese solape llega a +2,5 dBFS (recorta). Se añadió un `DynamicsCompressor` (umbral −3 dB,
  ratio 20) tras el maestro en `frontend/src/services/sound.js`; la auditoría falla si se quita.
- `frontend/test/sound_qa07.test.mjs`: cadena maestro → limitador → destino, alternativa sin limitador, tope de voces,
  `silenceAll` y nivel «Apagado» inmediato (con AudioContext simulado; sin altavoz).
- Primera ejecución: la Bienvenida (y `welcome_score`) se decide solo con `first_run.json`; una vez, y en tres arranques
  seguidos solo el primero la muestra. `welcome_score` solo lo reproduce la escena de `desktop.py`.

## Qué NO se prueba aquí (límite honesto)
El audio real en WKWebView (macOS) y WebView2 (Windows), el altavoz, la política de autoplay del sistema y la
sensación de volumen relativo exigen una persona delante de la app empaquetada. No se ha podido ejecutar en este entorno.

## Lista de verificación manual en la puerta de lanzamiento
Paquete empaquetado y firmado/instalado, perfil de datos NUEVO (borrar la carpeta de datos antes). Anota versión, SO,
modelo de equipo y salida de audio. Cada casilla: OK / FALLA / observación.

### macOS (WKWebView) — Apple silicon y, si se soporta, Intel
- [ ] Primer arranque: aparece la Bienvenida y suena `welcome_score` completo (6–7 s) sin cortes ni chasquidos.
- [ ] Las marcas del storyboard (aparición, formación, identidad, saludos, entrada) coinciden con la imagen a ojo.
- [ ] Segundo arranque inmediato (cerrar y abrir): NO hay Bienvenida ni música de bienvenida.
- [ ] Tercer arranque tras forzar la salida (Cmd+Q durante la Bienvenida): se repite UNA vez y luego no.
- [ ] Ajustes → Sonido → «Apagado»: nada suena en enviar, terminar tarea, error ni aviso.
- [ ] «Esenciales»: suenan resultado/atención; no suenan los micro-sonidos (copiar, fijar, paleta).
- [ ] «Completo»: suenan todos; el control de volumen da muestra al moverlo.
- [ ] Silencio inmediato: al pasar a «Apagado» con un sonido largo en marcha, se corta al instante.
- [ ] Simultaneidad: provocar error + plan listo + aprobación seguidos; no hay distorsión audible ni más de 3 voces.
- [ ] Sin foco (otra app delante): solo suenan los de atención y solo con «también en segundo plano».
- [ ] Incógnito: solo suenan incognito_on / incognito_off.
- [ ] Salida de audio cambiada en caliente (altavoz → auriculares): el sonido sigue funcionando.
- [ ] Modo «No molestar»/silencio del sistema respetado.

### Windows (WebView2)
- [ ] Primer arranque: Bienvenida y `welcome_score` completo, sin cortes ni chasquidos.
- [ ] Segundo arranque inmediato: sin Bienvenida ni música.
- [ ] Cierre forzado durante la Bienvenida: se repite una vez y luego no.
- [ ] Niveles «Apagado», «Esenciales» y «Completo» como en macOS.
- [ ] Silencio inmediato al apagar.
- [ ] Simultaneidad sin distorsión audible.
- [ ] Mezclador de volumen de Windows: la app aparece y respeta el volumen/silencio por aplicación.
- [ ] Dispositivo de audio cambiado en caliente.
- [ ] Ventana minimizada: no suena nada salvo lo permitido en segundo plano.

### Evidencia a adjuntar
- [ ] Salida de `scripts/qa07_audio_audit.py` del commit del release.
- [ ] Esta lista rellenada por persona y plataforma, archivada con el release (ver QA-09).
