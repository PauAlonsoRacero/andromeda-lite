# Desplegar con Docker (endurecido)

Docker Compose levanta el backend y el frontend. **Ollama no va en Docker**: corre en tu equipo y el contenedor lo alcanza sin que se publique su puerto.

```bash
docker compose up -d --build        # frontend en http://127.0.0.1 y API en http://127.0.0.1:8000 (solo tu equipo)
docker compose down                 # los datos se conservan (volúmenes andromeda_data y andromeda_logs)
```

## Qué está endurecido
| Medida | Backend | Frontend |
|---|---|---|
| Usuario sin privilegios | UID 1000 | UID 101 (nginx-unprivileged) |
| Capacidades | todas descartadas (`cap_drop: ALL`) | todas descartadas |
| Nuevos privilegios | prohibidos (`no-new-privileges`) | prohibidos |
| Sistema de archivos | solo lectura; escribe en `/app/data`, `/app/logs` y `/tmp` (memoria) | solo lectura; `/tmp` en memoria |
| Configuración | `./config` montada en **solo lectura** | — |
| Límites | 2 GB, 2 CPU, 256 procesos | 256 MB, 1 CPU, 128 procesos |
| Puertos | solo `127.0.0.1` | solo `127.0.0.1` |

Los datos viven en el volumen `andromeda_data` montado en `/app/data`. La imagen fija `ANDROMEDA_DATA_DIR=/app/data` (la misma ruta de siempre): sin esa variable la app buscaba una carpeta de usuario que el contenedor no tiene y los datos se perdían al recrearlo. Si ya tenías el volumen, se sigue usando tal cual.

## Ollama sin exponerlo a la red
El compose **no publica** el puerto 11434. El backend llega al Ollama de tu equipo por `host.docker.internal`.
- **Docker Desktop (macOS, Windows):** no hay que cambiar nada; Ollama sigue escuchando solo en `127.0.0.1`.
- **Linux:** `host.docker.internal` apunta a la puerta de enlace de la red del compose, **`172.28.0.1`** (subred fija). Ollama debe escuchar ahí y solo ahí:
  ```bash
  sudo systemctl edit ollama      # [Service]  Environment="OLLAMA_HOST=172.28.0.1:11434"
  ```
  Esa dirección existe cuando la red del compose está creada (`docker compose up` una vez); antes Ollama no podrá enlazarla. **Nunca** uses `OLLAMA_HOST=0.0.0.0`: lo haría alcanzable desde tu red local.
- **Comprobarlo:** `python scripts/check_ollama_exposure.py --allow-subnet 172.28.0.0/24` intenta conectar al puerto de Ollama en cada dirección de este equipo y sale con error si responde en una que no sea el bucle local ni el puente del compose. Solo mira este equipo: no sustituye a un escaneo desde otro equipo ni a un cortafuegos.

## Salud y diagnóstico
El contenedor se marca vivo con `backend/healthcheck.py`: un `200` o un `503` «degradado» (Ollama aún no está) con JSON cuentan como vivo; el resto, no. `docker compose logs backend` muestra el arranque.

## Qué se probó y qué no
Probado (`tests/test_v10_rel03_docker.py`): la configuración de compose, Dockerfile y Kubernetes, el healthcheck contra un servidor real y el detector de exposición. Arrancado el backend con la carpeta de la aplicación en solo lectura, datos en otra carpeta y `HOME` inexistente: responde. **No probado:** `docker compose up` completo (el entorno de desarrollo no tiene demonio de Docker); el CI lo ejecuta en cada cambio. Kubernetes: solo se valida con `kubeconform` en el CI, no se ha desplegado en un clúster.
