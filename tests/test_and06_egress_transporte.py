"""AND-06 · egress a nivel de TRANSPORTE: guarded_client, metadatos bloqueados por defecto, loopback (Ollama) permitido,
modo estricto opt-in, y test de arquitectura (sin clientes HTTP nuevos sin guardia). Solo hosts sintéticos."""
import ast
import asyncio
from pathlib import Path

import httpx
import pytest

from app.core import netpolicy
from app.core.netpolicy import NetPolicy, OfflineError, guarded_client, guarded_sync_client

CANARIO = "sk-CANARIO-SINTETICO-and06-0123456789"
RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _limpio():
    p = netpolicy.policy
    estado = (p._forced_offline, getattr(p, "_allow", None), getattr(p, "_block_private", False), getattr(p, "_block_metadata", True))
    p.set_offline(False); p.set_allowlist(None); p.set_block_private(False); p.set_block_metadata(True)
    yield
    p.set_offline(estado[0]); p.set_allowlist(estado[1]); p.set_block_private(estado[2]); p.set_block_metadata(estado[3])


def _spy(vistos, destino=None):
    def h(req):
        vistos.append(req)
        if destino and req.url.host == "a.ejemplo.invalid":
            return httpx.Response(302, headers={"location": destino})
        return httpx.Response(200, json={"ok": True})
    return httpx.MockTransport(h)


# ── valor por defecto seguro ──
@pytest.mark.parametrize("url", ["http://169.254.169.254/latest/meta-data/", "http://[fd00:ec2::254]/", "http://metadata.google.internal/x",
                                 "http://100.100.100.200/", "http://[::ffff:169.254.169.254]/"])
def test_metadatos_de_nube_bloqueados_por_defecto(url):
    with pytest.raises(OfflineError, match="metadatos"):
        NetPolicy().guard("test", url)


@pytest.mark.parametrize("url", ["http://127.0.0.1:11434/api/tags", "http://localhost:11434/", "http://[::1]:11434/", "http://192.168.1.20:11434/"])
def test_ollama_local_y_lan_siguen_permitidos_por_defecto(url):
    NetPolicy().guard("ollama", url)                       # no lanza


def test_modo_estricto_opt_in_bloquea_loopback_y_privadas():
    p = NetPolicy(); p.set_block_private(True)
    for url in ("http://127.0.0.1:11434/", "http://10.0.0.5/", "http://192.168.1.20/"):
        with pytest.raises(OfflineError):
            p.guard("test", url)
    p.guard("test", "https://api.ejemplo.invalid/")        # un nombre público pasa


# ── guardia en el transporte ──
def test_cliente_guardado_bloquea_en_el_transporte_sin_que_el_modulo_llame_a_guard():
    vistos = []
    p = NetPolicy(); p.set_allowlist(["permitido.invalid"])
    c = httpx.AsyncClient(transport=netpolicy.GuardedAsyncTransport("t", _spy(vistos), p))
    with pytest.raises(OfflineError, match="lista de salida"):
        asyncio.run(c.get("https://otro.invalid/"))
    assert vistos == []                                    # no llegó al transporte interno


def test_modo_sin_red_corta_el_cliente_guardado():
    vistos = []
    netpolicy.policy.set_offline(True)
    with pytest.raises(OfflineError, match="Sin red"):
        asyncio.run(guarded_client("t", transport=_spy(vistos)).get("https://api.ejemplo.invalid/"))
    assert vistos == []


@pytest.mark.parametrize("destino", ["http://169.254.169.254/latest/meta-data/", "http://[fd00:ec2::254]/"])
def test_redireccion_a_metadatos_se_corta_en_el_salto_aunque_el_cliente_siga_redirecciones(destino):
    vistos = []
    c = guarded_client("t", transport=_spy(vistos, destino), follow_redirects=True)
    with pytest.raises(OfflineError):
        asyncio.run(c.get("https://a.ejemplo.invalid/", headers={"Authorization": f"Bearer {CANARIO}"}))
    assert [r.url.host for r in vistos] == ["a.ejemplo.invalid"]        # el segundo salto jamás salió


def test_redireccion_a_otro_host_no_lleva_authorization():
    vistos = []
    c = guarded_client("t", transport=_spy(vistos, "https://b.ejemplo.invalid/x"), follow_redirects=True)
    asyncio.run(c.get("https://a.ejemplo.invalid/", headers={"Authorization": f"Bearer {CANARIO}"}))
    assert [r.url.host for r in vistos] == ["a.ejemplo.invalid", "b.ejemplo.invalid"]
    assert vistos[0].headers.get("authorization") == f"Bearer {CANARIO}"
    assert "authorization" not in vistos[1].headers


def test_cliente_sincrono_guardado_y_defaults_seguros():
    vistos = []
    netpolicy.policy.set_block_private(True)
    c = guarded_sync_client("t", transport=httpx.MockTransport(lambda r: (vistos.append(r), httpx.Response(200))[1]))
    with pytest.raises(OfflineError):
        c.get("http://127.0.0.1/")
    assert vistos == [] and c.follow_redirects is False and guarded_client("t").follow_redirects is False


# ── arquitectura: clientes HTTP directos solo los de la deuda conocida ──
# Deuda existente (módulos que ya llaman a policy.guard a mano o hablan con Ollama local). Solo puede ENCOGER: al migrar un
# módulo a guarded_client, quítalo de aquí (el test avisa). Un módulo nuevo con httpx.Client/urlopen/requests/aiohttp debe usar
# guarded_client/guarded_sync_client o llamar a policy.guard.
BASELINE = frozenset("""providers/tool_capabilities.py browser/policy.py context/kv_budget.py providers/model_class.py
core/model_pulls.py providers/ollama_compat.py core/setup_wizard.py providers/vision.py
eventlog/otlp.py providers/ollama_http.py memory/embeddings.py
memory/semantic_setup.py diagnostics/selftest_flow.py diagnostics/selftest_steps.py providers/ollama.py providers/openai_compat.py
routes/adr.py routes/agent.py routes/alerts.py routes/chat.py routes/chat_jobs.py routes/context.py routes/diagnostics.py routes/health.py
routes/images.py routes/improve.py routes/lab.py routes/memory.py routes/metrics.py routes/mlops.py routes/models.py routes/multimodal.py
routes/overview.py routes/status.py routes/storage.py routes/suggest.py routes/sysmon.py""".split())
EXENTOS = {"core/netpolicy.py", "core/safe_fetch.py"}          # implementan la guardia
GUARDIAS = ("guarded_client", "guarded_sync_client", "GuardedAsyncTransport", "GuardedTransport", "policy.guard", "safe_fetch")


def _usa_cliente_directo(tree: ast.AST) -> bool:
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            nm = getattr(n.func, "attr", getattr(n.func, "id", ""))
            base = getattr(getattr(n.func, "value", None), "id", "")
            if (base == "httpx" and nm in ("Client", "AsyncClient")) or nm in ("urlopen", "ClientSession") or base in ("requests", "aiohttp"):
                return True
    return False


def _escanea() -> dict[str, str]:
    out = {}
    for f in sorted((RAIZ / "backend" / "app").rglob("*.py")):
        txt = f.read_text(encoding="utf-8")
        try:
            tree = ast.parse(txt)
        except SyntaxError:
            continue
        if _usa_cliente_directo(tree):
            out[f.relative_to(RAIZ / "backend" / "app").as_posix()] = txt
    return out


def test_arquitectura_no_hay_clientes_http_nuevos_sin_guardia():
    nuevos = [rel for rel, txt in _escanea().items()
              if rel not in BASELINE and rel not in EXENTOS and not any(g in txt for g in GUARDIAS)]
    assert not nuevos, ("cliente HTTP directo sin guardia de egress en: " + ", ".join(nuevos) +
                        ". Usa app.core.netpolicy.guarded_client()/guarded_sync_client() o llama a policy.guard(...).")


def test_arquitectura_baseline_solo_encoge():
    vivos = set(_escanea())
    caducados = sorted(BASELINE - vivos)
    assert not caducados, f"ya no usan cliente directo (retíralos de BASELINE): {caducados}"
