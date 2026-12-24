# PMN-031 — Campaña de pruebas nativas por sistema operativo

**Estado de TODA la campaña: NO EJECUTADO.** Este documento es un guion; ningún resultado de aquí se ha obtenido en un macOS ni en un Windows reales.
Linux/CI simulado NO cuenta como macOS/Windows (regla PMN-031). Un soporte solo puede anunciarse cuando su fila tenga SO, versión de renderer, layout, build, comando exacto y resultado.
Preparado el 2026-12-06 sobre `beta-1.2.0`. Lo que sí se puede ejecutar sin SO real está en la sección 0 y se ejecutó (resultados en el informe del agente F2, no aquí).

## 0. Antes de empezar (ambos SO)

- Perfil NUEVO y aislado, nunca el personal: carpeta de datos temporal.
  - macOS: `export ANDROMEDA_DATA_DIR="$(mktemp -d)"`
  - Windows (PowerShell): `$env:ANDROMEDA_DATA_DIR = Join-Path $env:TEMP "andromeda-campana"; New-Item -ItemType Directory -Force $env:ANDROMEDA_DATA_DIR`
- Anota: SO y build (`sw_vers` / `winver`), versión de la app (Ajustes o `GET /api/diagnostics/compat`), motor web, layout de teclado, pantalla(s) y escala.
- Suite generada desde el registro de comandos (no necesita SO real; es el primer filtro): `cd frontend && node scripts/gen-command-suite.mjs` (código de salida 1 si algo falla).
- Pruebas de backend de esta ficha: `PYTHONPATH=backend:. python -m pytest -q tests/test_pmn025_energia.py tests/test_pmn027_window_bounds.py tests/test_pmn031_compat.py`.
- Pruebas de frontend: `cd frontend && npm test`.

## 1. macOS (WKWebView) — NO EJECUTADO

Arranque y humo (existentes en el repo):
1. `sh scripts/macos_smoke.sh` — herramientas, dependencias, Ollama duplicado, etc.
2. `python3 scripts/qa09_smoke_paquete.py --fuente` (fuente) y, con el paquete construido, `python3 scripts/qa09_smoke_paquete.py --bin Andromeda.app/Contents/MacOS/Andromeda`.
3. `python3 scripts/perf_reposo_fugas.py 150 15` — RSS sin pendiente tras el calentamiento (base para el ciclo suspender/despertar).

| # | Prueba | Pasos exactos | Resultado esperado | Estado |
|---|---|---|---|---|
| M1 | Compatibilidad | Abrir `Compatibilidad y primeros pasos` (evento `andromeda:open-hub` o comando `app.hub.open`) → pestaña Compatibilidad → Copiar informe | motor `WKWebView/WebKit` con versión; layout detectado o «no soportada»; `real_os_validated=false`; sin rutas `/Users/…` | NO EJECUTADO |
| M2 | Teclado ES/US | Con layout Español y luego U.S.: `⌘K`, `⌘,`, `⇧⌘.`; escribir `@ \ { } [ ] ~` con Option; tildes con tecla muerta | atajos funcionan; ningún carácter se pierde ni dispara comando | NO EJECUTADO |
| M3 | IME | Activar Pinyin/Kana; componer en el compositor y pulsar Enter durante la composición | Enter confirma la composición y NO envía el mensaje (hallazgo abierto: `Chat.jsx` no comprueba `isComposing`, ver INVENTARIO-comandos) | NO EJECUTADO |
| M4 | `⌘\`` | Pulsar `⌘\`` con dos ventanas | lo gestiona el SO; la app no lo captura (Dock.jsx sí lo usa: hallazgo abierto) | NO EJECUTADO |
| M5 | VoiceOver | `⌘F5` activa VoiceOver; flujo crear proyecto → chat → disparar aprobación → aprobar → ver artefacto SIN ratón | se anuncia «Esperando tu aprobación: <acción exacta>»; ninguna lectura por token; foco vuelve al compositor al resolver | NO EJECUTADO |
| M6 | Apariencia | Ajustes del Sistema → Apariencia Claro/Oscuro/Auto; Accesibilidad → Pantalla: Reducir movimiento, Aumentar contraste, Reducir transparencia | la app sigue al SO con tema = Sistema; cada opción cambia `data-*` en `<html>` (Inspector) | NO EJECUTADO |
| M7 | DPI / monitores | Mover la ventana entre pantalla Retina y no Retina; luego desconectar la externa | texto y foco intactos; refresco se vuelve a medir (data-hz); ventana visible tras desconectar | NO EJECUTADO |
| M8 | Suspensión | Con la app abierta y revisión de memoria elegible: `pmset sleepnow`, esperar 2 min, despertar; ver pestaña «Segundo plano» | pausa visible («Reanudando…»), UNA revisión como máximo, sin ráfaga; `GET /api/diagnostics/power` muestra `suspended:false` tras el asentamiento | NO EJECUTADO |
| M9 | Batería | Desenchufar (portátil); pestaña Segundo plano; `pmset -g batt` para contrastar | «En pausa por batería»; «Revisar ahora» manual sigue funcionando | NO EJECUTADO |
| M10 | Cerrar/Salir | `⌘W` y `⌘Q` con tarea activa y aprobación pendiente | no se aprueba nada; estado coherente al reabrir | NO EJECUTADO |

## 2. Windows (WebView2) — NO EJECUTADO

Arranque y humo:
1. `RUN-WINDOWS.bat` (arranque desde fuente) o el instalador de `packaging\build_windows.ps1`.
2. `py scripts\qa09_smoke_paquete.py --fuente` y, con el .exe, `py scripts\qa09_smoke_paquete.py --bin Andromeda.exe`.
3. `py scripts\verify_pc.py --quick` (entorno, llavero real).

| # | Prueba | Pasos exactos | Resultado esperado | Estado |
|---|---|---|---|---|
| W1 | Compatibilidad | Igual que M1 | motor `WebView2/Edge` con versión; `renderer.version` del servidor sale del registro (`pv`) | NO EJECUTADO |
| W2 | Teclado ES/US + AltGr | `Ctrl+K`, `Ctrl+,`, `Ctrl+Mayús+.`; AltGr+2 (`@`), AltGr+` (\`)… | AltGr (reportado como Ctrl+Alt) no dispara comandos; atajos funcionan | NO EJECUTADO |
| W3 | IME | Microsoft Pinyin/IME japonés; Enter durante composición | no envía (igual que M3) | NO EJECUTADO |
| W4 | `Alt+F4` | Cerrar con `Alt+F4` con tarea activa | cierre del SO; la app no lo intercepta | NO EJECUTADO |
| W5 | Narrator | `Win+Ctrl+Enter`; mismo flujo que M5 | igual que M5 | NO EJECUTADO |
| W6 | Contraste / forced-colors | Configuración → Accesibilidad → Temas de contraste («Aquatic»); mismo flujo | `data-forced-colors=1`; foco visible con color `Highlight`; ningún texto ilegible | NO EJECUTADO |
| W7 | DPI | Dos monitores 100/150/200 %; mover ventana; zoom 200 % del texto | sin recortes ni pérdida de foco; refresco re-medido | NO EJECUTADO |
| W8 | Suspensión | `rundll32.exe powrprof.dll,SetSuspendState 0,1,0` (o menú Inicio → Suspender); despertar | como M8 | NO EJECUTADO |
| W9 | Ahorro de batería | Activar «Ahorro de batería» y desenchufar | «En pausa por batería» | NO EJECUTADO |
| W10 | Runtime ausente | Equipo/VM sin WebView2: ejecutar el .exe | el informe de compatibilidad (o el diagnóstico del shell) dice que falta el runtime; no se borra ningún dato | NO EJECUTADO |

## 3. Evidencia a guardar por prueba

SO + build, versión de app, motor web + versión, layout, comando exacto, salida o captura (sin datos personales), fecha, resultado (PASA / FALLA / BLOQUEADA) y limpieza (carpeta temporal borrada; sin tocar el perfil personal). Una regresión bloquea la entrega.

## 4. Lo que esta campaña NO cubre

Calidad de modelos reales, rendimiento con Ollama (ver `scripts/verify_pc.py` y los banco-modelos), instaladores firmados y notarización.
