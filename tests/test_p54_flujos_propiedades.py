"""P54 (parte de permisos) · propiedades del pipeline comprobadas EXHAUSTIVAMENTE sobre el dominio finito (sin Hypothesis:
no se añade dependencia; recorrer todas las combinaciones es más fuerte que muestrear)."""
import inspect
import itertools
import subprocess
import sys
from pathlib import Path

from app.core import permissions as perm
from app.core.agent_loop import DenialCounter
from app.core.permissions import PIPELINE, Approval, Network, Policy, Sandbox, SessionState, ToolCall, decide

RIESGOS = perm.RISK
FUENTES = ("model", "user")
APROB = tuple(Approval)
SAND = tuple(Sandbox)
RED = tuple(Network)
ROOT = Path(__file__).resolve().parents[1]


def _todas():
    for risk, src, ap, sb, net, taint, deny in itertools.product(RIESGOS, FUENTES, APROB, SAND, RED, (False, True), (False, True)):
        pol = Policy(sandbox=sb, approval=ap, network=net, deny=("herr",) if deny else ())
        yield ToolCall(src, "herr", {"x": 1}, taint=taint, risk=risk), pol, deny


def test_a_un_deny_del_nivel_0_gana_siempre():
    for call, pol, deny in _todas():
        if deny:
            assert decide(call, pol).kind == "deny"


def test_b_con_contenido_externo_nada_que_cambie_se_permite_sin_preguntar():
    for call, pol, _ in _todas():
        if call.taint and call.risk in ("modify", "destructive", "execute", "system", "secrets", "network"):
            assert decide(call, pol).kind in ("ask", "deny"), (call, pol)


def test_b2_la_sesion_contaminada_equivale_a_taint():
    pol = Policy(approval=Approval.ASK_ON_RISK, network=Network.ON)
    for risk in ("modify", "execute", "network"):
        assert decide(ToolCall("model", "h", {}, risk=risk, session=SessionState(sees_untrusted=True)), pol).kind != "allow"


def test_c_tres_denegaciones_seguidas_detienen():
    c = DenialCounter()
    for _ in range(3):
        c.deny()
    assert c.stop


def test_d_modo_never_sin_reglas_amplias():
    from app.core import security_settings as ss
    r = ss.resolve(user={"permissions": {"mode": "never", "allow": ["run_command", "python3 *", "node *", "read_file"]}})
    assert r.settings["permissions"]["allow"] == ["read_file"]


def test_e_el_guard_nunca_recibe_texto_del_asistente():
    from app.core import guard
    params = inspect.signature(guard.evaluate).parameters
    assert list(params)[:3] == ["user_messages", "tool", "args"]
    src = inspect.getsource(perm.check)
    assert "assistant" not in src and "_USER_MSGS" in src


def test_pipeline_explicito_de_cuatro_niveles_puros():
    assert [f.__name__ for f in PIPELINE] == ["nivel0", "nivel1", "nivel2", "nivel3"]
    for call, pol, _ in itertools.islice(_todas(), 200):
        assert decide(call, pol) == decide(call, pol)                  # determinista


def test_los_diagramas_compilan_y_estan_registrados():
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "render_flows.py")], capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
