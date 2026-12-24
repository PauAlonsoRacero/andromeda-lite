"""Extensión de pytest para `andromeda test` (scripts/turbotest.py). Tres cosas, sin dependencias nuevas:

 · Mapa: qué archivos usa cada archivo de pruebas (código ejecutado, archivos leídos, carpetas recorridas). Solo con ANDROMEDA_TURBOTEST_OUT.
   Se mide al ejecutar, con `sys.monitoring` y los avisos de auditoría de Python; el grafo de imports no sirve aquí porque `app` importa casi todo.
 · Cuarentena: `@pytest.mark.quarantine(reason="…", until="AAAA-MM-DD")`. La prueba se ejecuta y su fallo no bloquea hasta esa fecha; después vuelve a bloquear.
 · Orden al azar reproducible: ANDROMEDA_TEST_SEED=<número> baraja los archivos y las pruebas de cada archivo.
"""
from __future__ import annotations

import datetime as dt
import inspect
import json
import os
import random
import sys
from collections import defaultdict
from pathlib import Path

import pytest

ROOT = str(Path(__file__).resolve().parents[1]) + os.sep
SALIDA = os.environ.get("ANDROMEDA_TURBOTEST_OUT", "").strip()
SEMILLA = os.environ.get("ANDROMEDA_TEST_SEED", "").strip()
MAX_DIAS = 30
# Lo que protege datos, permisos o red no se aparta: si falla, se arregla.
SIN_CUARENTENA = ("permis", "secur", "seguridad", "sandbox", "egress", "netpol", "policy", "privacy", "privacidad", "incognito", "secret", "redact", "aislamiento")
_FUERA = (".git/", ".turbotest/", ".pytest_cache", "frontend/node_modules")


# ── cuarentena ──
def cuarentena(marca, archivo: str, hoy: dt.date) -> str | None:
    """→ motivo si sigue vigente; None si caducó. ValueError si la marca no es válida."""
    motivo, hasta = str(marca.kwargs.get("reason") or "").strip(), marca.kwargs.get("until")
    if not motivo or not hasta:
        raise ValueError("quarantine necesita reason y until")
    try:
        fin = dt.date.fromisoformat(str(hasta))
    except ValueError as exc:
        raise ValueError(f"until no es una fecha AAAA-MM-DD: {hasta}") from exc
    if any(p in Path(archivo).name.lower() for p in SIN_CUARENTENA):
        raise ValueError("las pruebas de seguridad y privacidad no admiten cuarentena")
    if (fin - hoy).days > MAX_DIAS:
        raise ValueError(f"until pasa de {MAX_DIAS} días")
    return None if fin < hoy else motivo


def pytest_collection_modifyitems(config, items) -> None:
    hoy, malas = dt.date.today(), []
    for it in items:
        m = it.get_closest_marker("quarantine")
        if not m:
            continue
        try:
            motivo = cuarentena(m, str(it.fspath), hoy)
        except ValueError as exc:
            malas.append(f"{it.nodeid}: {exc}")
            continue
        if motivo:
            it.add_marker(pytest.mark.xfail(reason=f"cuarentena: {motivo}", strict=False))
    if malas:
        raise pytest.UsageError("\n".join(malas))
    if SEMILLA:
        # La semilla y el nombre deciden el orden, así que todos los procesos de xdist reúnen la misma lista.
        clave = {it.nodeid: random.Random(f"{SEMILLA}:{it.nodeid}").random() for it in items}          # noqa: S311 — orden, no criptografía
        archivo = {f: random.Random(f"{SEMILLA}:{f}").random() for f in {it.nodeid.split("::")[0] for it in items}}   # noqa: S311
        items.sort(key=lambda it: (archivo[it.nodeid.split("::")[0]], clave[it.nodeid]))


# ── mapa ──
class Mapa:
    ID = 4                                                       # libre: coverage usa el 1

    def __init__(self) -> None:
        self.uso = defaultdict(lambda: {"py": set(), "lee": set(), "dirs": set(), "fix": set()})
        self.lectores: dict[str, set[str]] = defaultdict(set)     # archivo de datos → módulos de la app que lo leen (por si queda en caché)
        self.fijas: dict[str, set[str]] = defaultdict(set)        # fixture de sesión → código que ejecuta
        self.lanza: set[str] = set()
        self.al_importar: dict[str, set[str]] = defaultdict(set)  # módulo → funciones que se ejecutan mientras se importa algo de la app
        self.rutas: dict[str, str] = {}
        self.actual, self.fixture = "", ""

    def codigo(self, f: str) -> str:
        """Ruta relativa del código del proyecto, o vacío. `sys.path` lleva «tests/../backend», de ahí normpath."""
        if f not in self.rutas:
            n = os.path.normpath(f) if f.startswith(ROOT) else ""
            self.rutas[f] = n[len(ROOT):].replace(os.sep, "/") if n.startswith(ROOT) and "site-packages" not in n and "node_modules" not in n else ""
        return self.rutas[f]

    def _rel(self, ruta) -> str | None:
        if isinstance(ruta, bytes):
            ruta = os.fsdecode(ruta)
        if not isinstance(ruta, str):
            return None
        if not os.path.isabs(ruta):
            ruta = os.path.join(os.getcwd(), ruta)
        if ".." in ruta:
            ruta = os.path.normpath(ruta)
        if not ruta.startswith(ROOT):
            return None
        rel = ruta[len(ROOT):].replace(os.sep, "/")
        return None if rel.startswith(_FUERA) or "__pycache__" in rel else rel

    def al_entrar(self, code, _offset):
        rel = self.codigo(code.co_filename)
        if rel:
            if code.co_name != "<module>" and code.co_flags & inspect.CO_OPTIMIZED:              # el cuerpo de una clase también avisa, y no es una función
                quien = self.importando()
                if quien and not quien.startswith("tests/test_"):
                    self.al_importar[rel].add(code.co_qualname.split(".<locals>")[0])
                elif quien and not self.actual:                   # un archivo de pruebas que llama a algo al cargarse
                    self.uso[quien]["py"].add(rel)
            if self.actual:
                (self.fijas[self.fixture] if self.fixture else self.uso[self.actual]["py"]).add(rel)
        return sys.monitoring.DISABLE

    def importando(self) -> str:
        """El módulo del proyecto que se está importando en este momento, o vacío."""
        marco = sys._getframe(2)
        while marco:
            if marco.f_code.co_name == "<module>" and (m := self.codigo(marco.f_code.co_filename)):
                return m
            marco = marco.f_back
        return ""

    def aviso(self, evento, args) -> None:
        if not self.actual or evento not in ("open", "os.scandir", "os.listdir", "subprocess.Popen"):
            return
        if evento == "open":
            rel = self._rel(args[0]) if args and not isinstance(args[0], int) else None
            if rel and (args[1] is None or (isinstance(args[1], str) and "r" in args[1])):
                if rel.endswith((".py", ".pyc")) and "importlib" in sys._getframe(1).f_code.co_filename:
                    return
                self.uso[self.actual]["lee"].add(rel)
                marco = sys._getframe(1)
                while marco:
                    m = self.codigo(marco.f_code.co_filename)
                    if m.startswith("backend/"):
                        self.lectores[rel].add(m)
                        break
                    marco = marco.f_back
        elif evento in ("os.scandir", "os.listdir"):
            rel = self._rel(args[0] if args[0] is not None else ".")
            if rel is not None and "importlib" not in sys._getframe(1).f_code.co_filename:
                self.uso[self.actual]["dirs"].add(rel.rstrip("/"))
        elif evento == "subprocess.Popen":
            orden = " ".join(map(str, args[1])) if isinstance(args[1], (list, tuple)) else str(args[1])
            if "python" in f"{args[0]} {orden}" or ROOT in orden:
                self.lanza.add(self.actual)

    def empezar(self, archivo: str) -> None:
        if archivo != self.actual:
            self.actual = archivo
            sys.monitoring.restart_events()

    def instalar(self) -> None:
        mon = sys.monitoring
        mon.use_tool_id(self.ID, "turbotest")
        mon.register_callback(self.ID, mon.events.PY_START, self.al_entrar)
        mon.set_events(self.ID, mon.events.PY_START)
        sys.addaudithook(self.aviso)

    def guardar(self) -> None:
        self.actual = ""
        sys.monitoring.set_events(self.ID, 0)
        sys.monitoring.free_tool_id(self.ID)
        datos = {"uso": {k: {a: sorted(b) for a, b in v.items()} for k, v in self.uso.items()}, "lectores": {k: sorted(v) for k, v in self.lectores.items()},
                 "fijas": {k: sorted(v) for k, v in self.fijas.items()}, "lanza": sorted(self.lanza), "al_importar": {k: sorted(v) for k, v in self.al_importar.items()}}
        # Con xdist cada proceso escribe su parte; turbotest.py las junta.
        Path(SALIDA).mkdir(parents=True, exist_ok=True)
        (Path(SALIDA) / f"{os.environ.get('PYTEST_XDIST_WORKER', 'main')}.json").write_text(json.dumps(datos), encoding="utf-8")


_MAPA = Mapa() if SALIDA and hasattr(sys, "monitoring") else None


def pytest_sessionstart(session) -> None:
    if _MAPA and (hasattr(session.config, "workerinput") or not getattr(session.config.option, "numprocesses", None)):     # el proceso que reparte no ejecuta pruebas
        _MAPA.instalar()


@pytest.hookimpl(tryfirst=True)
def pytest_make_collect_report(collector):
    if _MAPA and isinstance(collector, pytest.Module):
        sys.monitoring.restart_events()                           # cada archivo de pruebas se mide desde cero también al cargarse


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_protocol(item):
    if _MAPA:
        _MAPA.empezar(item.nodeid.split("::")[0])


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    larga = _MAPA and fixturedef.scope in ("session", "package")
    if larga:
        _MAPA.fixture = fixturedef.argname
        sys.monitoring.restart_events()
    yield
    if larga:
        _MAPA.fixture = ""
        sys.monitoring.restart_events()


def pytest_runtest_setup(item) -> None:
    if _MAPA and _MAPA.actual:
        _MAPA.uso[_MAPA.actual]["fix"].update(item.fixturenames)


def pytest_sessionfinish(session) -> None:
    if _MAPA and sys.monitoring.get_tool(_MAPA.ID) == "turbotest":
        _MAPA.guardar()
