# ADR — Motor de paneles (PANE-01): layout propio, no librería

**Estado:** aceptada (17-nov-2026). **Contexto:** hace falta un contenedor para terminal, navegador y archivos con cuatro zonas (derecha, abajo, flotante, maximizado), ventana externa, tamaño por zona y persistencia.

**Opciones evaluadas:** `dockview`, `golden-layout`, `rc-dock`. Las tres traen su propio árbol de paneles y pestañas arrastrables, no tienen adaptador para SolidJS (habría que escribirlo y mantenerlo) y añaden entre 100 y 300 kB al paquete para una necesidad que son cuatro zonas y un contenedor.

**Decisión:** layout propio. El modelo es una función pura (`services/dock.js`, ~100 líneas, probada en Node), el estado vive en `stores/dock.js` (disco por `/api/uistate/dock` + copia local) y `components/Dock.jsx` lo dibuja. Sin dependencias nuevas para el motor.

**Consecuencias:**
- El panel acoplado reserva su espacio en `<main>` con variables CSS (`--dock-r`, `--dock-b`): el chat no se recoloca debajo.
- Un solo contenedor con pestañas; no hay divisiones anidadas ni arrastrar pestañas entre zonas. Si algún día hacen falta, se reabre esta decisión.
- Al cambiar de pestaña se desmonta la anterior; el terminal sigue vivo en el servidor y se reanuda por id con su búfer.

# ADR — Visor integrado (PANE-03): fase 1 y fase 2

**Fase 1 (hecha):** `<iframe>` con `sandbox="allow-scripts allow-forms allow-popups-to-escape-sandbox"` (sin `allow-same-origin`: no comparte cookies, almacenamiento ni token con la app), `referrerpolicy="no-referrer"`, `allow=""`. Cada dirección pasa por `POST /api/browser/check`. Un servidor de desarrollo local solo se abre tras aprobarlo (`POST /api/browser/approve`, nunca el puerto de Andromeda). La CSP del documento (`frame-src`) admite únicamente loopback (`localhost`, `127.0.0.1`, `[::1]`) además de `'self'`.
**Límites conocidos:** no hay captura de pantalla (un iframe de otro origen no se puede capturar desde la app); páginas con `X-Frame-Options`/`frame-ancestors` no se incrustan (queda «Abrir en el navegador del sistema»); la comprobación de DNS no frena un *DNS rebinding* entre la comprobación y la conexión.

**Fase 2 (pendiente, decisión abierta):** motor de navegación propio (WebView/CDP aislado por perfil) que permita captura, descargas y permisos controlados. Requisitos que ya fija la fase 1: perfil efímero sin cookies compartidas, política de URL repetida **por petición** (no solo al abrir), permisos y descargas denegados por defecto y aprobación explícita de cada servidor local.
