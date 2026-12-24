# QA-09 · Paquetes nativos (WKWebView en macOS, WebView2 en Windows)

## Qué automatiza `scripts/qa09_smoke_paquete.py`
Con carpeta de datos, HOME, USERPROFILE y APPDATA **temporales** (datos reales de usuario fuera):

| Comprobación | Qué demuestra |
|---|---|
| `arranque_y_version` | el producto arranca y `/api/health/instance` da la versión de `VERSION` |
| `identificador_de_instancia_cambia` | cada arranque tiene su identificador (otra copia en el puerto se detecta) |
| `primera_ejecucion_datos_nuevos` | carpeta nueva ⇒ instalación nueva, Bienvenida sin ver |
| `audio_manifiesto_y_wav` | el manifiesto y cada WAV se sirven con tamaño, cabecera RIFF/WAVE y frecuencia correctos |
| `interfaz_servida`, `recursos_de_bienvenida_en_el_paquete` | la interfaz carga; con `--bundle` la escena, `first_run.py` y `dist` están dentro del paquete |
| `persistencia_tras_cierre_brusco` / `_limpio` | un ajuste (con caracteres no ASCII) sobrevive a un kill y a un cierre normal |
| `sin_escrituras_fuera_de_datos` | no se escribe fuera de las carpetas aisladas |

Uso:
```sh
# macOS (app compilada)
python3 scripts/qa09_smoke_paquete.py --bin dist/Andromeda.app/Contents/MacOS/Andromeda --bundle dist/Andromeda.app/Contents/Resources
# Windows (PowerShell)
python scripts\qa09_smoke_paquete.py --bin dist\Andromeda\Andromeda.exe --bundle dist\Andromeda
# Fuente (lo que corre en CI Linux)
python scripts/qa09_smoke_paquete.py --fuente
```
El resultado se archiva en `release_evidence/qa09/<versión>-<sistema>-<arq>-<modo>-<fecha>.json` y se adjunta al release.
Código de salida 1 si alguna comprobación FALLA. Las comprobaciones «omitido» no fallan pero impiden dar la plataforma por verificada.

## Estado de verificación (honesto)
- Ejecutado: modo `--fuente` en Linux. **No** se ha ejecutado contra un paquete real de macOS ni de Windows (no hay Mac/Windows aquí,
  ni PyInstaller con pywebview). El recorrido contra el paquete (`--bin`) está escrito pero sin probar: en el paquete el puerto es
  el primero libre de 8771–8775 y el ejecutable abre ventana, por lo que en CI de macOS/Windows hace falta sesión gráfica.
- Los datos aislados dependen de que el paquete respete `ANDROMEDA_DATA_DIR`/`HOME` (desktop.py usa `setdefault`): confirmarlo en el primer ejecutable.

## Lista manual de verificación (por plataforma, paquete instalado, perfil de datos NUEVO)
Anota versión, SO, equipo y quién la rellena. Archivar con el release junto al JSON de arriba.

### macOS · WKWebView
- [ ] Doble clic en la app firmada/notarizada: abre sin aviso de Gatekeeper no esperado y sin consola.
- [ ] Primer arranque: Splash/Bienvenida visibles, animación fluida, la escena termina y entra en la app.
- [ ] Suena `welcome_score` (autoplay permitido por la acción del usuario o política del sistema); sin cortes.
- [ ] Segundo arranque inmediato: sin Bienvenida; Splash breve.
- [ ] Cierre forzado durante la Bienvenida: se repite una vez y luego no.
- [ ] Ajustes → tema, idioma y diseño cambiados: persisten tras salir (Cmd+Q) y tras forzar la salida.
- [ ] Dos copias a la vez: la segunda avisa del identificador de instancia / puerto ocupado y no carga otra interfaz.
- [ ] Selector de carpeta nativo, atajos Cmd, pantalla completa, varios monitores/Retina.
- [ ] Apple silicon e Intel (si se publican ambos): arrancan los dos.
- [ ] Datos solo en `~/Library/Application Support/Andromeda`; desinstalar no deja nada fuera de ahí salvo lo documentado.

### Windows · WebView2
- [ ] Instalador/exe: SmartScreen y firma como se documenta en `docs/FIRMA.md`.
- [ ] WebView2 Runtime ausente: el instalador lo instala o el mensaje es claro.
- [ ] Primer arranque: Splash/Bienvenida visibles y fluidos; `welcome_score` suena.
- [ ] Segundo arranque inmediato: sin Bienvenida.
- [ ] Cierre desde el Administrador de tareas durante la Bienvenida: se repite una vez y luego no.
- [ ] Tema, idioma y diseño persisten tras reiniciar y tras matar el proceso.
- [ ] Dos copias: aviso por identificador de instancia/puerto, sin cargar la otra interfaz.
- [ ] Escalado 125 %/150 %, monitor secundario, modo oscuro del sistema.
- [ ] Datos solo en `%APPDATA%`/carpeta de datos de Andromeda; nada en la carpeta de instalación.

### Ambas
- [ ] Atajos de teclado, copiar/pegar, arrastrar archivos a la ventana.
- [ ] Audio: niveles Apagado/Esenciales/Completo, silencio inmediato (ver `qa07-audio-verificacion-manual.md`).
- [ ] Actualización desde la versión anterior empaquetada: ajustes y chats intactos (QA-10 R5).
- [ ] JSON de `scripts/qa09_smoke_paquete.py` adjunto y sin FALLA.
