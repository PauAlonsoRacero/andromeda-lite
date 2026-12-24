# Apple Silicon / ARM (Fase 6.3)

Estado: **nada de esto se ha ejecutado en un Mac**. Lo marcado «hecho» se probó con datos sintéticos o es documentación.

## Build arm64 nativa
- Hecho: `scripts/check_macho_arch.py <binario> --require arm64` lee la cabecera Mach-O y falla si el ejecutable es x86_64 (correría bajo Rosetta) o universal. 6 tests con cabeceras sintéticas.
- Comprobado en el código: `.github/workflows/release.yml` compila en `macos-latest` (GitHub lo ejecuta en arm64 hoy; **verifícalo**: si cambia, el runner puede volver a ser x86_64). `build_desktop.spec` no fija `target_arch` → PyInstaller compila para la arquitectura del intérprete que lo ejecuta.
- **Pendiente (tuyo, en el Mac):** tras `build_macos_app.command`, ejecutar `python scripts/check_macho_arch.py dist/Andromeda.app/Contents/MacOS/Andromeda --require arm64`. Y comprobar que el Python usado es arm64 (`python -c "import platform;print(platform.machine())"` → `arm64`).
- Se recomienda añadir ese comando como paso de CI tras el build de macOS (no lo he tocado en `release.yml` porque no puedo probarlo).

## Memoria unificada y límite de GPU
- `app/models/defaults.py::memory_budget` usa el **70 %** de la RAM unificada. **Es una suposición** (maestro 6.3: «se asume ~70–75 %»). Verifícalo: en macOS el límite de memoria cableada para la GPU se puede consultar con `sysctl iogpu.wired_limit_mb` (0 = valor por defecto del sistema). No lo he podido comprobar aquí.
- El detector antiguo (`hardware/detector.py`) estima la «VRAM» de un Mac como RAM−4/−5 GB (≥16 GB) o 65 % (<16 GB). Sirve para los *tiers* de la 1.x; el recomendador nuevo usa el 70 %. Hay dos criterios; conviene unificarlos cuando se mida en el equipo.

## Ollama y MLX (fuente secundaria)
- Un blog (dev.to, repost; **no** las notas de versión de Ollama) cuenta que desde Ollama v0.30.0 (13-may-2026) el motor MLX es la ruta por defecto en Apple Silicon, **solo en Macs con ≥32 GB de memoria unificada**; por debajo cae a llama.cpp/Metal sin avisar. Reportes de regresiones puntuales (p. ej. un fallo de `gemma4:12b` corregido en v0.30.5) según la misma fuente.
- Consecuencia práctica: con <32 GB no esperes la aceleración de MLX. Verifica con las notas de versión de Ollama antes de prometerlo en la interfaz.
- El maestro decía «MLX por defecto desde v0.40»; la fuente leída dice v0.30. **Contradicción sin resolver**: no la afirmes en la UI hasta leer las notas oficiales.

## NPU
Ningún runtime principal la usa hoy (según el maestro; no verificado por mí). No se construye nada propio.
