"""healthcheck.py — comprobación de salud del contenedor (REL-03).

`/api/health` responde 503 «degradado» cuando Ollama no está (el caso normal si Ollama corre en el equipo anfitrión y aún no se ha abierto):
el backend sí está vivo y atiende. `urlopen` lanza ante un 503, así que antes el contenedor se marcaba «unhealthy» y el frontend (que espera
`service_healthy`) no arrancaba. Aquí un 200 o un 503 con JSON y la clave «status» cuentan como vivo; cualquier otra cosa, no.
Solo biblioteca estándar. Sale con 0/1.   Uso: python healthcheck.py [url]
"""
import json
import sys
import urllib.error
import urllib.request

URL = "http://127.0.0.1:8000/api/health"


def vivo(url: str = URL, timeout: float = 5.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:      # noqa: S310 — URL local fija
            code, body = r.status, r.read(65536)
    except urllib.error.HTTPError as e:
        code, body = e.code, e.read(65536)
    except (urllib.error.URLError, OSError):
        return False
    if code not in (200, 503):
        return False
    try:
        datos = json.loads(body.decode("utf-8", "replace"))
    except (ValueError, TypeError):
        return False
    if not isinstance(datos, dict) or "status" not in datos:
        return False
    if code == 503:
        # DBG-022: un 503 solo cuenta como vivo si es el «degradado» propio de /api/health (Ollama ausente o sin especialistas):
        # lleva estado down/degraded. Un 503 JSON de otra cosa (proxy, fallo interno) NO.
        return datos.get("status") in ("down", "degraded")
    return True


if __name__ == "__main__":
    sys.exit(0 if vivo(*(sys.argv[1:2] or [URL])) else 1)
