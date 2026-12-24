# S-07: etiqueta exacta (no flotante). TODO: fijar también por digest (python:3.13.9-slim@sha256:...) con `docker buildx imagetools inspect`; no se pudo resolver sin acceso al registro.
# ── Build stage ────────────────────────────────────────────────────────────────
FROM python:3.13.9-slim AS builder

WORKDIR /app

# Dependencias del sistema para psutil y compilación
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Copiar requirements primero — cachea esta capa
# Lock con hashes (F63): dos builds del mismo commit instalan exactamente lo mismo.
COPY locks/server-linux.txt locks/server-linux.txt
RUN pip install --no-cache-dir --require-hashes -r locks/server-linux.txt

# ── Runtime stage ──────────────────────────────────────────────────────────────
FROM python:3.13.9-slim

WORKDIR /app

# Copiar dependencias del build stage
COPY --from=builder /usr/local/lib/python3.13/site-packages /usr/local/lib/python3.13/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Copiar código fuente
COPY . .

# Usuario sin privilegios (F28). UID 1000 = runAsUser del Deployment de Kubernetes (F24).
RUN useradd --uid 1000 --user-group --no-create-home --shell /usr/sbin/nologin andromeda \
    && mkdir -p /app/data /app/logs \
    && chown -R 1000:1000 /app/data /app/logs
USER 1000

EXPOSE 8000

ENV ANDROMEDA_ENVIRONMENT=production
ENV ANDROMEDA_PORT=8000
# REL-03: los datos viven SIEMPRE en el volumen /app/data (la misma ruta de antes: no se rompe ningún volumen). Sin esto la app
# resolvía la carpeta estándar del usuario (~/.local/share/Andromeda), que en este contenedor no existe: los datos se perdían al recrearlo.
ENV ANDROMEDA_DATA_DIR=/app/data
# Con el sistema de archivos de solo lectura: nada de .pyc y HOME en el único sitio escribible fuera de los volúmenes.
ENV PYTHONDONTWRITEBYTECODE=1
ENV HOME=/tmp

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD ["python", "/app/healthcheck.py"]

# Arrancar con factory pattern — obligatorio para el lifespan de FastAPI
CMD ["uvicorn", "app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
