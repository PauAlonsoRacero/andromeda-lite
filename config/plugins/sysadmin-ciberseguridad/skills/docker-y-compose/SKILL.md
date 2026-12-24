---
name: docker-y-compose
description: "Escribe, optimiza o revisa un Dockerfile o un docker-compose: imagen base fijada, multietapa, orden de capas para la caché, usuario no root, sin secretos en la imagen, healthcheck, redes, volúmenes y límites. Úsala cuando pidan crear o revisar un Dockerfile o un compose, o reducir el tamaño o mejorar la seguridad de una imagen."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file edit_file run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Docker y Compose"
  andromeda-triggers: "dockerfile dockerfiles docker-compose compose.yaml docker compose imagen docker multietapa multi-stage capas de la imagen tamaño de la imagen dockerignore healthcheck dockerizar dockerize container image imatge docker"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/docker-development/skills/docker-development"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Andromeda escribe y revisa los archivos; construir o arrancar contenedores lo hace la persona (o `run_command`, si docker está disponible y lo aprueba).

Entorno de empresa: todo cambio lleva ticket aprobado por alguien distinto de quien lo ejecuta, se prueba en preproducción antes de producción y deja evidencia para la auditoría.

**Dockerfile**
1. **Base**: etiqueta concreta, nunca latest; slim si basta (alpine usa musl: ojo con paquetes compilados de Python); binarios compilados → distroless o scratch.
2. **Caché**: copia primero los archivos de dependencias (requirements.txt, package.json, go.mod), instala, y después el código. Nada de COPY . . antes de instalar.
3. **Capas**: agrupa RUN relacionados y limpia la caché del gestor de paquetes en el mismo RUN (rm -rf /var/lib/apt/lists/*).
4. **Multietapa**: compilar en una etapa y copiar solo el artefacto a la final: sin compiladores, código fuente ni dependencias de desarrollo.
5. **Seguridad**: USER no root; secretos nunca en ENV ni ARG (secretos de BuildKit o variables al arrancar); .dockerignore con .git, .env y cachés.
6. **Arranque**: HEALTHCHECK, EXPOSE real y CMD en forma de lista.

**Compose**
7. Un servicio por proceso; depends_on con condición de servicio sano; red propia (la base de datos sin puertos publicados al anfitrión); volúmenes con nombre para los datos; variables en un .env no versionado; restart unless-stopped; límites de memoria y CPU.
8. Valida con docker compose config si está disponible.

## Ejemplo
Antes: python:latest, COPY . . y luego pip install, corre como root, 1,1 GB. Después: python:3.12-slim multietapa, requisitos copiados primero, usuario app, healthcheck a /health, unos 180 MB.

## Cuándo no usarla
Para manifiestos de Kubernetes (Kubernetes básico) o para saber si los contenedores en marcha están sanos (salud de servicios).

## Formato de salida
Archivo corregido completo y tabla cambio | motivo | efecto (tamaño, caché, seguridad).

## Verificación
Sin latest, sin root, sin secretos en capas, con healthcheck y .dockerignore; el compose valida sin errores.
