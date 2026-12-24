# docker-y-compose · revisión

## Alcance

- Activar para «Revisa este Dockerfile, la imagen pesa 1,2 GB».
- Dejar fuera «¿Están sanos los contenedores que tengo en marcha?».

## Evidencia para aceptar la entrega

Sin latest, sin root, sin secretos en capas, con healthcheck y .dockerignore; el compose valida sin errores.
