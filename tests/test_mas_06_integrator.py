"""MAS-06 Integrador por candidato/lote: M04 acepta el lote A+B necesario y rechaza contrato cambiado; fallido nunca llega al aceptado."""
from pathlib import Path

import pytest

from app.agent.mas_contract import ContractRegistry, ContractSpec
from app.agent.mas_integrator import DirAccepted, GateResult, Piece, integrate_batch, tree_fingerprint


@pytest.fixture
def base(tmp_path):
    b = tmp_path / "base"
    (b / "api").mkdir(parents=True)
    (b / "web").mkdir()
    (b / "api" / "svc.py").write_text("def get_user(id): return {}\n", encoding="utf-8")
    (b / "web" / "client.py").write_text("USER_ARG = 'id'\n", encoding="utf-8")
    (b / ".git").mkdir()
    (b / ".git" / "HEAD").write_text("no-copiar", encoding="utf-8")
    return b


@pytest.fixture
def accepted(tmp_path, base):
    import shutil
    a = tmp_path / "accepted"
    shutil.copytree(base, a)
    return a


def runner_juntos(cand: Path, pieces):
    """Solo pasa si A y B están a la vez: el servidor pide `user_id` y el cliente lo manda."""
    srv = (cand / "api" / "svc.py").read_text(encoding="utf-8")
    cli = (cand / "web" / "client.py").read_text(encoding="utf-8")
    ok = ("user_id" in srv) == ("user_id" in cli)
    return GateResult(ok, tree_fingerprint(cand), "ok" if ok else "cliente y servidor desalineados", ("e2e::usuario",))


def A():
    return Piece("A", {"api/svc.py": "def get_user(user_id): return {}\n"}, ("api",), local_green=True)


def B():
    return Piece("B", {"web/client.py": "USER_ARG = 'user_id'\n"}, ("web",), local_green=True)


def snap(d):
    return {p.relative_to(d).as_posix(): p.read_text(encoding="utf-8") for p in d.rglob("*") if p.is_file()}


def test_lote_AB_atomico_se_acepta_aunque_cada_diente_solo_no_pase(base, accepted):
    for solo in (A(), B()):                                                    # imposible commit verde por diente
        v = integrate_batch([solo], base_dir=base, runner=runner_juntos, publish=DirAccepted(accepted).publish)
        assert v.status == "rejected" and not v.published
    assert "user_id" not in snap(accepted)["api/svc.py"]
    v = integrate_batch([A(), B()], base_dir=base, runner=runner_juntos, publish=DirAccepted(accepted).publish)
    assert v.status == "accepted" and v.published and v.evidence["scope"] == "batch"
    assert v.evidence["isolated_green_ignored"] == ["A", "B"]
    s = snap(accepted)
    assert "user_id" in s["api/svc.py"] and "user_id" in s["web/client.py"]
    assert not list(accepted.rglob("*.tmp-int"))


def test_la_base_original_no_se_toca_y_el_candidato_se_borra(base, tmp_path):
    antes = snap(base)
    visto, con_git = [], []

    def runner(c, p):
        visto.append(c)
        con_git.append((c / ".git").exists())
        return runner_juntos(c, p)
    v = integrate_batch([A(), B()], base_dir=base, runner=runner, work_dir=tmp_path)
    assert v.status == "accepted" and not v.published and snap(base) == antes
    assert not visto[0].exists() and con_git == [False]                        # el temporal ya no existe y no arrastra .git


def test_candidato_fallido_nunca_llega_al_aceptado(base, accepted):
    antes = snap(accepted)
    pub = []
    malo = Piece("A", {"api/svc.py": "def get_user(user_id): return {}\n"}, ("api",))
    v = integrate_batch([malo], base_dir=base, runner=runner_juntos, publish=lambda c, r: pub.append(r))
    assert v.status == "rejected" and pub == [] and snap(accepted) == antes
    boom = integrate_batch([A(), B()], base_dir=base, runner=lambda c, p: 1 / 0, publish=lambda c, r: pub.append(r))
    assert boom.status == "rejected" and pub == [] and "ZeroDivisionError" in boom.reasons[0]


def test_no_se_reutiliza_el_verde_de_otro_arbol(base):
    verde_aislado = "huella-de-la-pieza-A-sola"
    v = integrate_batch([A(), B()], base_dir=base, runner=lambda c, p: GateResult(True, verde_aislado, "verde de A"))
    assert v.status == "rejected" and "no se reutiliza" in v.reasons[0]


def test_contrato_cambiado_se_rechaza_y_tambien_una_pieza_sin_contrato(base):
    reg = ContractRegistry()
    reg.register(ContractSpec("api", "1.0", {"get_user": "get_user(user_id) -> dict"}))
    a = Piece("A", {"api/svc.py": "x=1\n"}, ("api",), contract=reg.get("api").stamp(), exports={"get_user": "get_user(user_id) -> dict"})
    b = Piece("B", {"web/client.py": "y=1\n"}, ("web",), contract=reg.get("api").stamp())
    ok = lambda c, p: GateResult(True, tree_fingerprint(c))  # noqa: E731
    assert integrate_batch([a, b], base_dir=base, runner=ok, contracts=reg).status == "accepted"
    reg.update(ContractSpec("api", "1.1", {"get_user": "get_user(user_id, full) -> dict"}))
    v = integrate_batch([a, b], base_dir=base, runner=ok, contracts=reg)
    assert v.status == "rejected" and sum("contrato cambiado" in r for r in v.reasons) == 2
    sin = Piece("C", {"web/c.py": "z=1\n"}, ("web",))
    assert "no declara contrato" in integrate_batch([sin], base_dir=base, runner=ok, contracts=reg).reasons[0]
    nueva = Piece("A", {"api/svc.py": "x=1\n"}, ("api",), contract=reg.get("api").stamp(), exports={"get_user": "get_user(user_id) -> dict"})
    assert any("firma distinta" in r for r in integrate_batch([nueva], base_dir=base, runner=ok, contracts=reg).reasons)


def test_el_contrato_cambia_mientras_se_prueba(base):
    reg = ContractRegistry()
    reg.register(ContractSpec("api", "1.0", {"f": "f()"}))
    p = Piece("A", {"api/a.py": "1\n"}, ("api",), contract=reg.get("api").stamp())

    def runner(c, pieces):
        reg.update(ContractSpec("api", "2.0", {"f": "f(x)"}))
        return GateResult(True, tree_fingerprint(c))
    v = integrate_batch([p], base_dir=base, runner=runner, contracts=reg, publish=lambda c, r: pytest.fail("no debe publicar"))
    assert v.status == "rejected" and "contrato cambiado" in v.reasons[0]


@pytest.mark.parametrize("files,owned,msg", [({"../fuera.txt": "x"}, ("api",), "no segura"), ({"/etc/x": "x"}, ("api",), "no segura"),
                                              ({"web/x.py": "x"}, ("api",), "fuera de sus recursos"), ({}, ("api",), "sin archivos")])
def test_rutas_inseguras_y_ownership(base, files, owned, msg):
    v = integrate_batch([Piece("P", files, owned)], base_dir=base, runner=lambda c, p: pytest.fail("no debe ejecutar"))
    assert v.status == "rejected" and any(msg in r for r in v.reasons)


def test_solapamiento_y_base_distinta_y_lote_vacio(base):
    a = Piece("A", {"api/x.py": "1"}, ("api",))
    b = Piece("B", {"api/x.py": "2"}, ("api",))
    run = lambda c, p: pytest.fail("no debe ejecutar")  # noqa: E731
    assert any("solapamiento" in r for r in integrate_batch([a, b], base_dir=base, runner=run).reasons)
    assert any("base distinta" in r for r in integrate_batch([a], base_dir=base, runner=run, base_sha="aaa", expected_base_sha="bbb").reasons)
    assert integrate_batch([], base_dir=base, runner=run).reasons == ["lote vacío"]
    assert any("duplicados" in r for r in integrate_batch([a, a], base_dir=base, runner=run).reasons)


def test_publicacion_a_medias_restaura_el_aceptado(base, accepted):
    antes = snap(accepted)

    def publica_mal(cand, rels):
        d = DirAccepted(accepted)
        orig = Path.exists
        n = {"c": 0}

        def raro(self):
            n["c"] += 1
            if n["c"] == 2:
                raise OSError("disco lleno")
            return orig(self)
        Path.exists = raro
        try:
            d.publish(cand, rels)
        finally:
            Path.exists = orig
    v = integrate_batch([A(), B()], base_dir=base, runner=runner_juntos, publish=publica_mal)
    assert v.status == "rejected" and not v.published and snap(accepted) == antes
