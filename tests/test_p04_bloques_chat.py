"""P4 (cierre): los bloques andromeda:* del chat usan el mismo contador de denegaciones y un tope por respuesta."""
from app.core import file_actions as fa
from app.core.agent_loop import DenialCounter


def _bloques(n, path="x"):
    return "\n".join(f'```andromeda:write path="{path}{i}.txt"\nhola\n```' for i in range(n))


def test_tope_de_bloques_por_respuesta_y_contador_compartido(monkeypatch, tmp_path):
    from app.core import permissions as perm
    from app.core.workspace import Workspace
    monkeypatch.setattr(perm, "check", lambda call, project_root=None, policy=None:
                        perm.Decision("deny", "política", "write_new", "d"))
    c = DenialCounter()
    fa.set_denials("conv1", c)
    ws = Workspace(root=tmp_path)
    ok, pend, den = fa._gate(fa.find_actions(_bloques(5)), ws, False, None, conv_id="conv1")
    assert len(den) == 3 and c.stop                       # tras 3 seguidas se para: las 2 restantes no se evalúan
    assert c.total == 3
    acts = fa.find_actions(_bloques(fa.MAX_BLOCKS_PER_RESPONSE + 5))
    assert len(acts) == fa.MAX_BLOCKS_PER_RESPONSE


def test_el_contador_se_reinicia_con_exito(monkeypatch, tmp_path):
    from app.core import permissions as perm
    from app.core.workspace import Workspace
    kinds = iter(["deny", "deny", "allow", "deny"])
    monkeypatch.setattr(perm, "check", lambda call, project_root=None, policy=None:
                        perm.Decision(next(kinds), "r", "write_new", "d"))
    c = DenialCounter()
    fa.set_denials("c2", c)
    ok, pend, den = fa._gate(fa.find_actions(_bloques(4)), Workspace(root=tmp_path), False, None, conv_id="c2")
    assert len(ok) == 1 and len(den) == 3 and c.stop is None and c.consecutive == 1
