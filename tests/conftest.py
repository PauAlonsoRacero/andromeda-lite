"""
conftest.py — Fixtures compartidas para los tests de Andromeda.

El problema principal: FastAPI necesita ejecutar el lifespan (startup)
para que app.state quede inicializado. En tests usamos un mock completo
para no depender de Ollama ni de hardware real.
"""

import asyncio
import os
import sys
import tempfile

# ── Aislamiento de los datos de la suite ──────────────────────────────────
# Debe ocurrir ANTES de importar nada de la aplicación: varios módulos leen
# ANDROMEDA_DATA_DIR al importarse y su valor por defecto ("data") es una ruta
# RELATIVA, así que sin esto la suite escribe bases de datos y hasta un
# mcp_secrets.json dentro del propio repositorio, y contamina las ejecuciones
# siguientes (un documento indexado por un test hacía fallar a otro).
# Modo test: reduce los timeouts de sondeo de Ollama. Sin esto cada arranque de
# la aplicación espera a que fallen todas las URLs candidatas (~2,6 s) y, con
# más de 300 tests, eso son minutos de espera pura.
os.environ.setdefault("ANDROMEDA_ENVIRONMENT", "test")
os.environ.setdefault("ANDROMEDA_SINGLE_MODEL", "0")          # el modo «un solo LLM» tiene sus propias pruebas (test_single_model)
os.environ.setdefault("ANDROMEDA_SECRETS_BACKEND", "file")      # F46: los tests nunca tocan el llavero real del sistema
os.environ.setdefault("ANDROMEDA_SEARCH_CONSENT_ASSUME", "1")   # las pruebas de búsqueda no pasan por el diálogo de consentimiento
# Aislamiento frente al equipo (Fase 0.6): la suite debe pasar igual con Ollama encendido y apagado. Se apunta a un puerto
# cerrado (9, «discard») y, en el autouse de abajo, se vacían las URLs candidatas del descubridor.
os.environ["OLLAMA_HOST"] = "http://127.0.0.1:9"
os.environ.setdefault("ANDROMEDA_OLLAMA_BASE_URL", "http://127.0.0.1:9")

# Con pytest-xdist cada worker hereda el entorno del maestro: sin directorio propio compartirían la misma base de datos.
if os.environ.get("PYTEST_XDIST_WORKER") or not os.environ.get("ANDROMEDA_TEST_DATA_DIR"):
    _test_data_dir = tempfile.mkdtemp(prefix="andromeda-tests-")
    os.environ["ANDROMEDA_TEST_DATA_DIR"] = _test_data_dir
    os.environ["ANDROMEDA_DATA_DIR"] = _test_data_dir
    if not os.environ.get("ANDROMEDA_KEEP_TEST_DATA"):
        # Cada proceso/worker deja ~180 MB (versions/…) en /tmp: se borra al salir (ANDROMEDA_KEEP_TEST_DATA=1 lo conserva).
        import atexit as _atexit
        import shutil as _shutil
        _atexit.register(_shutil.rmtree, _test_data_dir, ignore_errors=True)

    # Fijar la variable no basta: algunos módulos caen a Path.home() y otros a
    # la ruta relativa "data", que apunta al repositorio. Redirigir el home de
    # la suite cierra esa vía de escape de una vez, en lugar de ir parcheando
    # test por test (13 ficheros escribían en data/ antes de esto).
    from pathlib import Path as _Path
    _real_home = _Path.home
    _fake_home = _Path(_test_data_dir) / "home"
    _fake_home.mkdir(parents=True, exist_ok=True)
    _Path.home = staticmethod(lambda: _fake_home)
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

# QA-01 (v10): registro opcional de rutas llamadas (ANDROMEDA_QA_ROUTES_OUT); sin la variable no hace nada.
pytest_plugins = ["_rutas_llamadas", "_turbotest"]      # _turbotest (1.2): cuarentena, orden al azar y mapa de `andromeda test`

import _windows
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

# ── Token de sesión (F21) ────────────────────────────────────────────────────
# La app exige X-Andromeda-Token en todo método con efectos. Los tests fijan un
# token conocido y los clientes httpx/TestClient lo envían por defecto; un test
# que quiera probar la ausencia o un token erróneo lo sobrescribe pasando
# headers={"X-Andromeda-Token": ""} al crear el cliente.
os.environ.setdefault("ANDROMEDA_SESSION_TOKEN", "andromeda-test-session-token")


_windows.textos_con_lf()


def _con_token_por_defecto(cls):
    original = cls.__init__

    def __init__(self, *args, **kwargs):
        headers = dict(kwargs.pop("headers", None) or {})
        if not any(k.lower() == "x-andromeda-token" for k in headers):
            headers["X-Andromeda-Token"] = os.environ["ANDROMEDA_SESSION_TOKEN"]
        original(self, *args, headers=headers, **kwargs)

    cls.__init__ = __init__


import httpx as _httpx  # noqa: E402

_con_token_por_defecto(_httpx.Client)
_con_token_por_defecto(_httpx.AsyncClient)
try:                                    # Starlette TestClient usa `httpx2` cuando está instalado (si no, `httpx`)
    import httpx2 as _httpx2

    _con_token_por_defecto(_httpx2.Client)
    _con_token_por_defecto(_httpx2.AsyncClient)
except ImportError:
    pass

# Aseguramos que el backend esté en el path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'backend'))


# ── Helpers ───────────────────────────────────────────────────────────────────

def make_fake_hardware():
    from app.models.schemas import HardwareInfo
    return HardwareInfo(
        os="Linux",
        cpu_model="Test CPU",
        cpu_cores=8,
        ram_total_gb=16.0,
        ram_available_gb=8.0,
        gpus=[],
        total_vram_gb=0.0,
        acceleration="cpu",
        max_tier=1,
    )


def make_fake_policy():
    from app.models.schemas import HardwarePolicy
    return HardwarePolicy(
        tier=1,
        max_parallel=1,
        recommended_quant="Q4_K_M",
        max_context_tokens=2048,
        strategy_budget="conservative",
        can_run_verifier=False,
        safe_vram_threshold_gb=2.0,
        eligible_strategies=["single", "hardware_aware_fallback"],
    )


def make_fake_registry():
    """Registry real cargado desde el YAML real del proyecto."""
    from app.specialists.registry import SpecialistRegistry
    config_path = os.path.join(
        os.path.dirname(__file__), '..', 'config', 'specialists.yaml'
    )
    return SpecialistRegistry(config_path)


def make_fake_settings(tmp_path):
    from app.config import Settings
    return Settings(
        environment="test",
        port=8000,
        ollama_base_url="http://localhost:11434",
        frontend_url="http://localhost",
        max_parallel_specialists=1,
        telemetry_enabled=True,
        telemetry_db_path=str(tmp_path / "traces.db"),
        specialists_config_path=os.path.join(
            os.path.dirname(__file__), '..', 'config', 'specialists.yaml'
        ),
        hardware_policies_path=os.path.join(
            os.path.dirname(__file__), '..', 'config', 'hardware_policies.yaml'
        ),
        mlops_enabled=False,
        mlops_db_path=str(tmp_path / "mlops.db"),
    )


async def make_fake_tracer(db_path: str):
    """TraceStore real sobre SQLite temporal."""
    from app.observability.store import TraceStore
    store = TraceStore(db_path)
    await store.init()
    return store


def make_fake_metrics():
    from app.observability.metrics import MetricsCollector
    return MetricsCollector()


def make_fake_mlops_tracker(db_path: str):
    from app.mlops.tracker import MLOpsTracker
    return MLOpsTracker(db_path=db_path, mlflow_uri=None)


def make_fake_policy_engine():
    from app.hardware.policy import PolicyEngine
    config_path = os.path.join(
        os.path.dirname(__file__), '..', 'config', 'hardware_policies.yaml'
    )
    return PolicyEngine(config_path)


# ── Fixture principal ─────────────────────────────────────────────────────────

@pytest_asyncio.fixture
async def app_client():
    """
    Cliente HTTP con la app completamente inicializada en modo test.
    Todos los componentes son reales excepto Ollama (mockeado).
    """
    from app import create_app

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        application = create_app()

        # Inicializar todo el app.state manualmente (simula el lifespan)
        hardware    = make_fake_hardware()
        settings    = make_fake_settings(tmp_path)
        registry    = make_fake_registry()
        policy_eng  = make_fake_policy_engine()
        policy      = make_fake_policy()
        trace_store = await make_fake_tracer(str(tmp_path / "traces.db"))
        from app.observability.tracer import AndromedalTracer
        tracer      = AndromedalTracer(trace_store)
        metrics     = make_fake_metrics()
        mlops       = make_fake_mlops_tracker(str(tmp_path / "mlops.db"))

        application.state.hardware      = hardware
        application.state.settings      = settings
        application.state.registry      = registry
        application.state.policy_engine = policy_eng
        application.state.policy        = policy
        application.state.tracer        = tracer
        application.state.store         = trace_store  # TraceStore real (traces.py)
        application.state.metrics       = metrics
        application.state.mlops_tracker = mlops
        application.state.memory_store  = None   # sin memoria en tests
        application.state.mcp_manager   = None   # sin MCP en tests
        application.state.project_context = None

        async with AsyncClient(
            transport=ASGITransport(app=application),
            base_url="http://test",
        ) as client:
            yield client


@pytest.fixture
def app():
    """App sin estado inicializado — solo para unit tests que no llaman a endpoints."""
    from app import create_app
    return create_app()


@pytest.fixture(autouse=True)
def _entorno_como_estaba():
    """Cada prueba devuelve `os.environ` como lo encontró. La app y varios scripts fijan variables al arrancar (carpeta de datos, base
    de memoria, idioma, espacio de trabajo) y las pruebas siguientes del mismo proceso heredaban los datos de otra según el orden."""
    antes = dict(os.environ)
    yield
    for k in os.environ.keys() - antes.keys():
        if k != "PYTEST_CURRENT_TEST":
            del os.environ[k]
    for k, v in antes.items():
        if os.environ.get(k) != v and k != "PYTEST_CURRENT_TEST":
            os.environ[k] = v


@pytest.fixture(autouse=True)
def _restore_mcp_config():
    """Devuelve config/mcp_servers.yaml a su estado original tras cada test.

    Los tests que activan un servidor MCP escriben en el fichero REAL del
    repositorio. Si uno falla a medias deja un `enabled: true` puesto, lo que
    hace fallar a otros tests según el orden de ejecución y, peor, deja el
    repositorio modificado.
    """
    from pathlib import Path
    cfg = Path(__file__).resolve().parent.parent / "config" / "mcp_servers.yaml"
    original = cfg.read_text(encoding="utf-8") if cfg.exists() else None
    yield
    if original is not None and cfg.read_text(encoding="utf-8") != original:
        cfg.write_text(original, encoding="utf-8")


@pytest.fixture(scope="session")
def shared_client():
    """Cliente compartido por toda la sesión, para tests que solo LEEN.

    Crear la aplicación cuesta ~2,6 s (arranca el lifespan completo) y se hacía
    27 veces, así que la suite tardaba más de dos minutos. Dos minutos es
    suficiente para dejar de ejecutarla antes de cada commit, que es justo
    cuando más sirve.

    Los tests que modifican estado deben seguir creando su propia aplicación
    con un directorio de datos propio: compartir estado entre ellos provoca
    fallos que dependen del orden de ejecución.
    """
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture(autouse=True)
def _reset_ollama_cache():
    """Olvida el resultado cacheado de buscar Ollama entre tests.

    La caché evita re-sondear todas las URLs en cada petición (260 ms cuando
    Ollama está apagado), pero entre tests debe limpiarse: si no, un test que
    levanta un servidor falso no lo detecta porque queda el fallo del anterior.
    """
    try:
        from app.ollama_resolver import reset_cache
        reset_cache()
    except Exception:
        pass
    yield


def pytest_collection_modifyitems(config, items):
    """Los tests que lanzan un navegador (tests/test_e2e_*.py) llevan la marca `e2e` sin tocar cada archivo."""
    import pytest
    _windows.marcar(items)
    for it in items:
        if os.path.basename(str(it.fspath)).startswith("test_e2e_"):
            it.add_marker(pytest.mark.e2e)


@pytest.fixture(autouse=True)
def _aislamiento_parcial_en_windows(request, monkeypatch):
    if _windows.acepta_parcial(request.node):
        monkeypatch.setenv("ANDROMEDA_SANDBOX_ALLOW_PARTIAL", "1")
    yield


@pytest.fixture(autouse=True)
def _sin_ollama_del_equipo(monkeypatch):
    """Ningún test debe encontrar el Ollama real de la máquina (instalado o no). Los que necesitan uno levantan el suyo."""
    import app.ollama_resolver as r
    monkeypatch.setattr(r, "CANDIDATE_URLS", ["http://127.0.0.1:9"])
    r.reset_cache()
    yield


@pytest.fixture(autouse=True)
def _registro_como_estaba():
    """Varias pruebas apagan el registro de diagnóstico al terminar: las que lo inspeccionan después no veían nada."""
    from app.observability import diagnostics as diag
    antes = diag._enabled
    yield
    if diag._enabled != antes:
        diag.set_enabled(antes)


@pytest.fixture(autouse=True)
def _equipo_neutro():
    """Batería y carga reales del equipo quedan en objetos únicos del proceso: sin esto, una app de prueba abierta antes en un portátil
    sin enchufar pausaba el trabajo de fondo de las pruebas siguientes."""
    from app.core.power_policy import POLICY
    from app.hardware.sysmon import SAMPLER
    POLICY.configure(None)
    POLICY.set_power("unknown")
    POLICY._suspended, POLICY._resumed_at, POLICY._suspended_at = False, None, None
    SAMPLER.ring.clear()
    yield


@pytest.fixture(autouse=True)
def _red_como_estaba():
    """La política de red es única en el proceso: una prueba que deja puesto «Sin red» hacía fallar a otras según el orden."""
    from app.security.netpolicy import policy
    claves = ("_forced_offline", "_allow", "_block_private", "_block_metadata")
    antes, estaba, so = {k: getattr(policy, k) for k in claves if hasattr(policy, k)}, policy.offline(), os.name
    yield
    os.name = so                                           # una prueba que simula otro sistema aún no lo ha devuelto y pathlib fallaría
    for k in claves:
        if k in antes:
            setattr(policy, k, antes[k])
        elif hasattr(policy, k):
            delattr(policy, k)
    if policy.offline() and not estaba:                    # lo apagó en los ajustes de una app de prueba que ya no existe
        policy.configure(None)


@pytest.fixture(autouse=True)
def _buscadores_sin_pausa():
    """Un test que simule «HTTP 202» no debe dejar a un buscador en pausa para los siguientes."""
    try:
        from app.core import web_search
        web_search._bloqueado_hasta.clear()
    except Exception:                                   # noqa: BLE001
        pass
    yield


@pytest.fixture(autouse=True)
def _sesion_de_permisos_limpia():
    """P36/P49: el estado de sesión y los mensajes del usuario viven en ContextVars; en pytest todas las pruebas comparten
    hilo, así que se limpian para que una prueba no herede la «contaminación» de otra (en la app cada petición tiene la suya)."""
    try:
        from app.core import permissions as _perm
        t1, t2 = _perm._SESSION.set(None), _perm._USER_MSGS.set(())
    except Exception:  # noqa: BLE001
        yield
        return
    yield
    _perm._SESSION.reset(t1)
    _perm._USER_MSGS.reset(t2)


# ── AND-31 · fixture OPT-IN: «red cortada» a nivel de socket ───────────────────────────────────────────────
@pytest.fixture
def sin_red(monkeypatch):
    """Bloquea toda conexión de socket que no sea loopback (connect, connect_ex, create_connection y resolución de nombres externos).
    Devuelve la lista de intentos bloqueados (vacía = nada intentó salir). Solo existe para quien la pide: no es autouse."""
    import ipaddress
    import socket as _s

    intentos: list[str] = []

    def _loop(host) -> bool:
        h = (host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)).strip("[]").lower()   # anyio pasa bytes
        if h in ("localhost", ""):
            return True
        try:
            a = ipaddress.ip_address(h)
        except ValueError:
            return False
        return a.is_loopback

    def _dir(addr):
        return addr[0] if isinstance(addr, (tuple, list)) and addr else addr

    orig_connect, orig_ex, orig_cc, orig_gai = _s.socket.connect, _s.socket.connect_ex, _s.create_connection, _s.getaddrinfo

    def connect(self, addr):
        if self.family == getattr(_s, "AF_UNIX", None) or _loop(_dir(addr)):
            return orig_connect(self, addr)
        intentos.append(f"connect:{_dir(addr)}")
        raise OSError("red cortada por la prueba (sin_red)")

    def connect_ex(self, addr):
        if self.family == getattr(_s, "AF_UNIX", None) or _loop(_dir(addr)):
            return orig_ex(self, addr)
        intentos.append(f"connect_ex:{_dir(addr)}")
        return 101                                           # ENETUNREACH

    def create_connection(address, *a, **k):
        if not _loop(_dir(address)):
            intentos.append(f"create_connection:{_dir(address)}")
            raise OSError("red cortada por la prueba (sin_red)")
        return orig_cc(address, *a, **k)

    def getaddrinfo(host, *a, **k):
        if host is not None and not _loop(host):
            intentos.append(f"getaddrinfo:{host}")
            raise _s.gaierror(_s.EAI_NONAME, "red cortada por la prueba (sin_red)")
        return orig_gai(host, *a, **k)

    monkeypatch.setattr(_s.socket, "connect", connect)
    monkeypatch.setattr(_s.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(_s, "create_connection", create_connection)
    monkeypatch.setattr(_s, "getaddrinfo", getaddrinfo)
    return intentos
