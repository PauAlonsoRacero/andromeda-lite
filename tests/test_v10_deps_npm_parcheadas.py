"""Dependabot #1-#7 (11-nov-2026): el lock del frontend no puede volver a versiones con avisos publicados.

- vite ≥ 8.3.8 (GHSA-rq7h-c2jc-7f22 server.fs.allow; launch-editor GHSA-698v-4r3x-3vcv y el de existsSync en Windows)
- launch-editor ≥ 2.14.2 donde aparezca
- seroval y seroval-plugins ≥ 1.6.11 (GHSA-f86p-h4j2-7qgj, GHSA-9wx9-5pv9-3349)
- follow-redirects ≥ 1.16.3 (vía axios), minimatch ≥ 11.0.1 (GHSA-g3hv-75wg-m249, solo herramientas de lint)
"""
import json
from pathlib import Path

LOCK = Path(__file__).resolve().parents[1] / "frontend" / "package-lock.json"
MINIMOS = {"vite": (8, 3, 8), "launch-editor": (2, 14, 2), "launch-editor-middleware": (2, 14, 2), "seroval": (1, 6, 11),
           "seroval-plugins": (1, 6, 11), "follow-redirects": (1, 16, 3), "minimatch": (11, 0, 1)}


def _v(s: str) -> tuple:
    return tuple(int(x) for x in s.split("-")[0].split(".")[:3])


def test_ninguna_dependencia_con_aviso_conocido_por_debajo_del_parche():
    paquetes = json.loads(LOCK.read_text(encoding="utf-8"))["packages"]
    vistos = set()
    for ruta, info in paquetes.items():
        nombre = ruta.rsplit("node_modules/", 1)[-1]
        if nombre in MINIMOS and info.get("version"):
            vistos.add(nombre)
            assert _v(info["version"]) >= MINIMOS[nombre], f"{ruta} {info['version']} < {MINIMOS[nombre]}"
    assert {"vite", "seroval", "follow-redirects"} <= vistos
