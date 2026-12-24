# Arquitectura, amenazas y plataformas

Documento de referencia para quien audita o contribuye. Dice **qué hay, qué se protege y con qué prueba**; donde no hay prueba, lo dice. Es coherente con [SECURITY.md](../../SECURITY.md): ninguna garantía de aquí es mayor que la de allí. Detalle de módulos: [architecture.md](../architecture.md) (histórico, de la 1.0).

## 1. Procesos y datos

```mermaid
flowchart LR
  subgraph Equipo del usuario
    UI["Interfaz SolidJS<br/>(ventana pywebview o navegador)"]
    API["Backend FastAPI/Uvicorn<br/>127.0.0.1:8000"]
    OLL["Ollama<br/>127.0.0.1:11434 (proceso aparte)"]
    SBX["Procesos hijos: herramientas, conectores MCP,<br/>ejecución de código (con o sin aislamiento)"]
    FS[("Datos: SQLite, artefactos, versiones,<br/>copias, claves (llavero del sistema)")]
    WS[("Carpeta de trabajo del usuario")]
  end
  NET(("Internet: solo si lo activas<br/>búsqueda, fetch_url, conectores remotos,<br/>descarga de modelos, comprobar actualizaciones"))
  UI -- "HTTP + SSE, token de sesión" --> API
  API -- "HTTP local" --> OLL
  API --> FS
  API -- "lee/escribe con permisos" --> WS
  API -- "lanza y vigila" --> SBX
  API -. "con tu permiso" .-> NET
```

- **Escritorio** (`desktop.py`): hilo del backend + ventana nativa; Ollama lo lanza la app solo si el ajuste está activo (CORE-05: registro de procesos con dueño, cierre por grupo).
- **Docker**: nginx sin privilegios sirve la interfaz y hace de proxy `/api`; el backend corre endurecido; Ollama queda en el equipo ([desplegar-docker.md](../desplegar-docker.md)).
- **Datos** en una única carpeta resuelta por `core/paths.py` (CORE-01). Escrituras atómicas (`core/fsutil`, `version_store`). Artefactos: `<datos>/artifacts/<id>/` con revisiones ([ART-01](../dev/art01-contrato-artefactos.md)).
- **Sin telemetría saliente.** Las trazas son SQLite local ([privacidad-telemetria.md](../privacidad-telemetria.md)).

## 2. Superficies de ataque y mitigaciones

«Probado» = hay una prueba automática que falla si la mitigación se rompe (en Linux). Lo no probado se dice en la última columna.

| Superficie | Amenaza | Mitigación | Prueba | No probado / límite |
|---|---|---|---|---|
| API local | Otra aplicación o una web abierta en el navegador llama a la API | Escucha en `127.0.0.1`; rechaza clientes no locales; token de sesión para todo método con efectos; comprobación de origen; límites de ritmo | [orígenes](../../tests/test_v10_sec06_origenes.py), [ritmo](../../tests/test_v10_sec06_ratelimit.py), [token en lecturas](../../tests/test_p32_token_en_lecturas.py), [F21/F43](../../tests/test_security_f21_f43.py) | Un proceso del mismo usuario en el mismo equipo puede leer ficheros del usuario: no es una frontera |
| Contenido generado (HTML, SVG, documentos, artefactos) | Script en una vista previa lee datos o llama a la API | Origen opaco con CSP `sandbox` sin `allow-same-origin`, `connect-src 'none'`; visor de diseños con `nonce` y `postMessage` validado | [Chromium real](../../tests/test_p29_artefacto_aislado_chromium.py), [CSP](../../tests/test_preview_csp_phase9.py), [artefactos](../../tests/test_v10_art_artefactos.py), [estudio](../../tests/test_e2e_studio.py) | WKWebView (macOS) y WebView2 (Windows) |
| Ejecución de código y herramientas | El modelo ejecuta algo dañino o sale de la carpeta | Permisos por categoría con aprobación visible; modos de permisos; rutas sensibles bloqueadas; entorno mínimo sin secretos; límites y cancelación del árbol de procesos | [matriz](../../tests/test_v10_sec07_matriz_permisos.py), [permisos](../../tests/test_p6_p48_permisos.py), [rutas](../../tests/test_v10_sec04_rutas_sensibles.py), [sandbox](../../tests/test_v10_sec01_sandbox_run.py), [aislamiento](../../tests/test_p72_aislamiento.py) | bwrap, Seatbelt, AppContainer y WSL reales; el aislamiento **no** equivale a una máquina virtual ([matriz de funciones](#3-matriz-de-funciones-por-plataforma)) |
| Conectores MCP y paquetes | Cadena de suministro (paquete sin versión, comando alterado, contenido contaminado) | Versión exacta obligatoria; comando exacto mostrado y aprobado (huella); nada se activa al importar; entorno mínimo por conector | [versiones](../../tests/test_mcp_pinned_versions_f48.py), [instalación confirmada](../../tests/test_v10_sec02_instalacion_confirmada.py), [importación](../../tests/test_v10_sec10_importacion.py), [contaminado](../../tests/test_mcp_contaminado_14.py), [plugins](../../tests/test_v10_doc03_plugins.py) | Conectores reales de terceros; un servidor aprobado tiene los permisos que le diste |
| Credenciales | Clave en argumentos, registros, errores o al modelo | Llavero del sistema (o archivo 0600); resolución única; referencias opacas al modelo; redacción en errores e informes | [secretos](../../tests/test_v10_sec03_secretos.py), [credenciales](../../tests/test_p71_credenciales.py), [llavero](../../tests/test_secrets_keyring.py) | Tokens de `mcp-remote` en `~/.mcp-auth` (fuera del almacén; ver SECURITY.md) |
| Salidas de red y privacidad | Datos que salen sin saberlo | Modo «Sin red»; búsqueda y descargas solo con acción o ajuste; registro de salidas (motivo y servidor, no contenido); Incógnito | [egress](../../tests/test_audit_egress_phase5.py), [búsqueda](../../tests/test_search_privacy_f81.py), [incógnito](../../tests/test_incognito_privacy.py), [salidas y arranques](../../tests/test_v10_sec11_salidas_y_arranques.py) | Lo que hagan el motor de búsqueda o el proveedor que elijas con tu consulta |
| Actualizaciones | Release manipulada o repositorio falso | Repositorio canónico fijo (otro solo en desarrollo); `SHA256SUMS` firmado con Ed25519; sin firma válida no se ofrece descarga; notas saneadas; nunca instala solo | [actualizaciones](../../tests/test_v10_rel05_actualizaciones.py), [firma y SBOM](../../tests/test_v10_rel04_firma_sbom.py), [puerta](../../tests/test_v10_rel02_puerta.py) | La clave pública de producción aún no existe: hasta entonces la app dice «no se puede comprobar la autoría». Firma de Windows y macOS sin ejecutar en un runner real |
| Contenedor | Escape o abuso de privilegios | Sin root, sin capacidades, sin nuevos privilegios, raíz de solo lectura, límites, puertos a localhost, Ollama no publicado | [Docker](../../tests/test_v10_rel03_docker.py) | `docker compose up` no ejecutado en este entorno (lo hace el CI) |
| Datos en disco | Lectura por otro usuario; pérdida | Escrituras atómicas, versiones y copias con vista previa; permisos 0600 en secretos | [copias](../../tests/test_backup_f76.py) | Las bases SQLite y las copias **no están cifradas**: usa el cifrado de disco del sistema |
| Contenido externo (páginas, documentos) | Inyección de instrucciones al modelo | Contenido externo marcado como no fiable; en turnos con contenido externo, crear archivos pide confirmación | [barreras](../../tests/test_v10_sec12_barreras.py), [seguridad](../../tests/test_security_phase11.py) | Un modelo puede seguir instrucciones maliciosas: las barreras limitan el daño, no lo eliminan |

## 3. Matriz de funciones por plataforma

Fuente: [aislamiento-P72.md](../aislamiento-P72.md), [PRUEBA-MACOS.md](../PRUEBA-MACOS.md), [windows-wsl.md](../windows-wsl.md) y el estado de cada entrega. «Probado» significa **ejecutado con pruebas automáticas**; «Sin probar» significa que el código existe pero no se ha ejecutado en ese sistema.

| Función | Linux | macOS | Windows |
|---|---|---|---|
| Backend, chat y memoria | Probado (CI) | CI ejecuta la suite; uso real sin verificar | CI ejecuta la suite; uso real sin verificar |
| Ventana de escritorio (pywebview) | Sin probar | WKWebView: sin probar | WebView2: sin probar |
| Vista previa aislada (CSP) | Probado en Chromium | Sin probar en WKWebView | Sin probar en WebView2 |
| Ejecución con aislamiento | bwrap (sin probar en real); `unshare` **no** aísla | Seatbelt (sin probar) | AppContainer (sin probar); `jobobject` y WSL **no** aíslan |
| Terminal integrada | Probado | Sin probar | **No disponible** |
| Conectores MCP nativos | Probado con servidores simulados | Sin probar | Sin probar |
| Conectores en Docker/Podman | Lanzadores simulados | Lanzadores simulados | Lanzadores simulados; WSL aparte |
| Instalador firmado | No se construye | **Sin firmar** (sin credenciales) | **Sin firmar** (sin credenciales) |
| Estudio de artefactos | Probado (backend y Chromium) | Sin probar en WKWebView | Sin probar en WebView2 |
| Actualizaciones verificadas por firma | Probado con claves de prueba | Igual | Igual |

## 4. Lo que este documento NO garantiza
- No hay auditoría externa ni prueba de penetración: las «pruebas» son las automáticas del repositorio.
- Las garantías de aislamiento dependen del sistema y de que el motor (bwrap, Seatbelt, AppContainer, Docker) esté disponible; si no lo está, la aplicación lo dice y bloquea la ejecución cuando se pide aislamiento obligatorio.
- Un modelo local puede equivocarse o ser engañado; la defensa es limitar lo que puede hacer y pedir aprobación, no confiar en que no lo intentará.

## 5. Revisión técnica
Esta versión se redactó contrastando cada fila con el código y las pruebas citadas (enlaces comprobados por `scripts/check_docs.py`). **No ha pasado una revisión por una segunda persona**: queda como paso pendiente antes de presentarla como definitiva.
