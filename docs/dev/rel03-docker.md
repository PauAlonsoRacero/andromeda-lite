# REL-03 · Docker y despliegue endurecido (18-nov-2026)

Guía de uso: [docs/desplegar-docker.md](../desplegar-docker.md). Aquí, lo medido.

**Hallazgo corregido.** Ni el compose, ni la imagen, ni el ConfigMap de Kubernetes fijaban `ANDROMEDA_DATA_DIR`. Desde CORE-01 la app resuelve la carpeta estándar del usuario (`~/.local/share/Andromeda`), que en la imagen (usuario 1000 sin carpeta personal) no existe: los datos no iban al volumen `/app/data` y se perdían al recrear el contenedor. Ahora la imagen y el compose fijan `ANDROMEDA_DATA_DIR=/app/data` (la ruta relativa que usaban las versiones anteriores, por lo que los volúmenes existentes se siguen leyendo) y el ConfigMap también.
**Segundo hallazgo.** El `healthcheck` usaba `urlopen`, que lanza ante el 503 «degradado» que da `/api/health` sin Ollama: el backend quedaba `unhealthy` y el frontend (`service_healthy`) no arrancaba. Nuevo `backend/healthcheck.py` (200 o 503 con JSON y `status` = vivo).

**Medido aquí (Linux, sin Docker):** el backend arranca y contesta (`smoke_http.py`) con la carpeta de la aplicación montada en **solo lectura** (mount namespace con `unshare -rm`), `HOME` inexistente, `/tmp` en tmpfs y los datos en otra carpeta escribible (`ANDROMEDA_DATA_DIR`). Escribió en el directorio de datos y en nada más.
**No probado:** `docker compose up` real (no hay demonio de Docker; lo ejecuta el nuevo paso «Smoke test del compose endurecido» del CI, que además comprueba `ReadonlyRootfs` y `CapDrop`), nginx con raíz de solo lectura (se apoya en que `nginx-unprivileged` usa `/tmp`), la imagen en un clúster Kubernetes real, ni el acceso a Ollama desde el contenedor en Linux con `OLLAMA_HOST=172.28.0.1`.
