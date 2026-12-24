# ── Etapa 1: Build con Node ───────────────────────────────────────────────────
# Misma versión que docker-compose.dev.yml. TODO: fijar por digest.
FROM node:22.21.0-alpine AS builder

WORKDIR /app

# Copiar package.json primero — cachea esta capa si no cambian las dependencias
COPY package*.json ./
RUN npm ci

# Copiar el resto del código y compilar
COPY . .
# Cache-buster: invalida la caché de esta capa en cada build para evitar
# servir frontend viejo. El valor cambia con cada reconstrucción.
ARG CACHE_BUST=unknown
RUN echo "build: $CACHE_BUST" && npm run build
# Resultado en /app/dist

# ── Etapa 2: Servir con nginx ─────────────────────────────────────────────────
# Sin root y con versión fija (F25/F66). Escucha en 8080: un usuario normal no puede abrir el 80.
FROM nginxinc/nginx-unprivileged:1.31.7-alpine3.24

# Copiar los archivos compilados
COPY --from=builder --chown=101:101 /app/dist /usr/share/nginx/html

# Copiar la configuración de nginx (proxy + SSE + SPA fallback)
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 8080

# nginx arranca automáticamente con el CMD por defecto de la imagen
