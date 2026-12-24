# Probar Andromeda Lite 1.4 en macOS

Lo de aquí **no se ha podido ejecutar en un Mac** (el desarrollo y la CI de esta tanda corren en Linux). Los tests de `tests/test_macos_14.py` simulan rutas, órdenes y perfiles; lo demás hay que verlo en el portátil.

## 1. Preparar
```sh
xcode-select --install          # da git; si ya lo tienes, ignóralo
brew install python@3.13 node ollama   # o lo que uses
python3 -m venv .venv && . .venv/bin/activate
pip install -r backend/requirements.txt -r backend/requirements-dev.txt
cd frontend && npm ci && npm run build && cd ..
```

## 2. Comprobación automática (2 minutos)
```sh
sh scripts/macos_smoke.sh
```
Comprueba git y worktrees, que `sandbox-exec` (Seatbelt) funciona y bloquea escribir fuera de /private/tmp, que `osascript` existe y pasa los tests del modo Code. Si algo falla, pega la salida.

## 3. A mano (solo se puede ver con ventana)
| Qué | Cómo | Esperado |
|---|---|---|
| Selector nativo (app de escritorio) | `python desktop.py` → barra lateral → **Code** → **Examinar…** | Cuadro de Finder; al elegir carpeta se registra. Cancelar no muestra error |
| Selector nativo (navegador) | `python -m uvicorn ...` y abrir en Safari → Examinar… | Cuadro de `osascript`; la primera vez macOS puede pedir permiso de Automatización |
| Aislamiento | Code → Terminal → `touch ~/fuera.txt` | Falla (Operation not permitted). `echo hola > ok.txt` en la carpeta del proyecto funciona. Debe poner «Isolation: seatbelt» |
| Worktrees | Code → Git → crear `prueba` | Crea `<carpeta>-wt-prueba` junto a la tuya y la selecciona |
| Terminal | `ls`, `git status`, `ls | wc -l` (marca «tuberías») | Salida correcta; `sleep 200` corta por tiempo |
| MCP por proyecto | Code → MCP → pegar JSON con un servidor `npx`/`uvx` → Guardar → activar | Aparece el evento y sus herramientas piden permiso |
| Rutas | Registrar una carpeta dentro de `/tmp` o `/var/...` | Se guarda ya resuelta (`/private/tmp/...`) y no da error |

## 3b. Voz (a mano)
- Ajustes → Voz: «Leer las respuestas en voz alta» debe venir **apagado**. Elige una voz «Premium/Mejorada» y pulsa **Probar voz**. Si solo salen voces básicas: Ajustes del Sistema → Accesibilidad → Contenido hablado → Voz del sistema → Gestionar voces.
- El modelo de dictado se descarga solo (~150 MB, huggingface.co) unos segundos después de abrir la app, **si** el motor `faster-whisper` va en la build; si no, Ajustes → Voz lo indica.

- **Voz neuronal (Piper):** Ajustes → Voz → «Voz neuronal» → instalar motor (consentimiento; se descarga aparte, no va en la app) y una voz de tu idioma; pulsa Probar. Comprueba: que descarga y arranca el binario en macOS (si Gatekeeper lo bloquea, dilo), que la lectura de una respuesta larga va por frases sin cortes y que quitar la voz vuelve a las del sistema.

## 3c. Chats de Code vs. chat normal (a mano)
- Crea un chat en «Chat» y otro en «Code»: cada historial solo lista los suyos. En el menú «+» → «Convertir a Code / a chat» comprueba que pide carpeta al pasar a Code y que al volver conserva el contenido.
- Nota: las conversaciones de Code anteriores a esta versión aparecen como chats normales.

## 4. Reranker con modelo (opcional)
Apagado por defecto. Para medir si un modelo concreto compensa (necesita Ollama en marcha y el modelo descargado):
```sh
python scripts/rerank_bench.py qwen3:4b llama3.2:3b
```
Compara con BM25 en hit@1, hit@3, hit@5, MRR y segundos por consulta. Si un modelo no mejora hit@1 y MRR, o tarda mucho en el portátil, déjalo apagado. Para usarlo: `ANDROMEDA_RERANK_MODEL=qwen3:4b` antes de arrancar.

## 5. Si la interfaz muestra «EvalError … unsafe-eval»
Era la política de seguridad (CSP) bloqueando el puente JS de pywebview en WebKit. `desktop.py` ya activa `ANDROMEDA_CSP_EVAL=1` fuera de Windows (solo añade `'unsafe-eval'` a `script-src`). Si aun así algo se bloquea: `ANDROMEDA_CSP=report-only python desktop.py` (solo informa, no bloquea) y pásame la consola.

## 6. Límites conocidos (macOS)
- Seatbelt (`sandbox-exec`) está «obsoleto» por Apple pero sigue funcionando; si en tu versión no, el smoke lo dice y Code corre **sin aislamiento** (la pestaña Terminal lo indica).
- Un worktree guarda su `.git` apuntando al repositorio principal: dentro del aislamiento el agente **no puede hacer `git commit`** (solo escribe en la carpeta del worktree). Los commits se hacen fuera.
- La terminal no es interactiva (sin pty): nada de `vim`, `top` ni contraseñas.
- Los servidores MCP del proyecto corren con tus permisos y sin aislamiento.
- Gatekeeper: la app sin firmar/notarizar se abre desde Ajustes del Sistema → Privacidad y seguridad → Abrir igualmente (ver `docs/FIRMA.md`).
- DuckDB y python-pptx no van en la app empaquetada (decisión pendiente).
