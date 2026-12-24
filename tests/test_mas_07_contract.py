"""MAS-07 ContractSpec y validators: cambiar firma/versión invalida los consumidores afectados."""
import pytest

from app.agent.mas_contract import (ContractError, ContractRegistry, ContractSpec, diff, extract_py_signatures, validate_consumer,
                                    validate_provider)


def spec(v="1.0", **sym):
    return ContractSpec("api", v, sym or {"get_user": "get_user(id: int) -> dict", "list_users": "list_users() -> list"})


def test_validacion_de_la_spec():
    for bad in (dict(name="no valido!", version="1", symbols={"a": "a()"}), dict(name="a", version="x", symbols={"a": "a()"}),
                dict(name="a", version="1", symbols={}), dict(name="a", version="1", symbols={"a": " "})):
        with pytest.raises(ContractError):
            ContractSpec(**bad)
    assert spec().symbols["get_user"] == "get_user(id: int) -> dict"
    assert ContractSpec("a", "1", {"f": "f(  x )"}).symbols["f"] == "f( x )"        # firma normalizada
    assert spec().fingerprint == spec().fingerprint and spec("1.1").fingerprint != spec().fingerprint


def test_cambiar_firma_invalida_solo_consumidores_afectados():
    inval = []
    reg = ContractRegistry(on_invalidate=lambda ids, why: inval.append((ids, why)))
    reg.register(spec())
    reg.add_consumer("front-usuario", "api", ["get_user"])
    reg.add_consumer("front-lista", "api", ["list_users"])
    reg.add_consumer("e2e", "api")                                                   # usa todo el contrato
    nuevo = ContractSpec("api", "2.0", {"get_user": "get_user(id: str) -> dict", "list_users": "list_users() -> list"})
    r = reg.update(nuevo)
    assert r["diff"]["changed"] == ["get_user"] and sorted(r["invalidated"]) == ["e2e", "front-usuario"]
    assert reg.is_stale("front-lista") is None and "1.0→2.0" in reg.is_stale("front-usuario")
    assert inval[0][0] == r["invalidated"]
    reg.rebuilt("front-usuario")
    assert reg.is_stale("front-usuario") is None and reg.is_stale("e2e")


def test_simbolo_eliminado_invalida_y_anadido_no():
    reg = ContractRegistry()
    reg.register(spec())
    reg.add_consumer("c1", "api", ["list_users"])
    reg.add_consumer("c2", "api", ["get_user"])
    mas = ContractSpec("api", "1.1", {**spec().symbols, "nuevo": "nuevo() -> None"})
    assert reg.update(mas)["invalidated"] == []
    sin = ContractSpec("api", "1.2", {"get_user": "get_user(id: int) -> dict", "nuevo": "nuevo() -> None"})
    assert reg.update(sin)["invalidated"] == ["c1"]


def test_firma_cambiada_sin_subir_version_y_bajar_version_se_rechazan():
    reg = ContractRegistry()
    reg.register(spec("1.0"))
    with pytest.raises(ContractError, match="sin subir"):
        reg.update(ContractSpec("api", "1.0", {"get_user": "get_user(id: str) -> dict", "list_users": "list_users() -> list"}))
    with pytest.raises(ContractError, match="no puede bajar"):
        reg.update(spec("0.9"))
    assert reg.get("api").version == "1.0"                                           # el rechazo no deja estado a medias


def test_solo_version_no_invalida_pero_la_marca_vieja_ya_no_vale():
    reg = ContractRegistry()
    reg.register(spec("1.0"))
    old = reg.get("api").stamp()
    reg.add_consumer("c", "api", ["get_user"])
    assert reg.update(spec("1.1"))["invalidated"] == [] and reg.is_stale("c") is None
    assert "contrato cambiado" in reg.check_stamp(old) and reg.check_stamp(reg.get("api").stamp()) is None
    assert reg.check_stamp(None) and reg.check_stamp({"name": "zzz"})


def test_validators_proveedor_y_consumidor_y_extra():
    s = spec()
    assert validate_provider(s, dict(s.symbols)) == []
    errs = validate_provider(s, {"get_user": "get_user(id: str) -> dict"})
    assert any("firma distinta" in e for e in errs) and any("falta" in e for e in errs)
    assert validate_provider(s, dict(s.symbols), extra=[lambda sp, ex: ["regla extra rota"]]) == ["regla extra rota"]
    assert validate_consumer(s, {"get_user": "get_user(id: int) -> dict"}) == []
    assert len(validate_consumer(s, {"get_user": "get_user(id: str) -> dict", "borrado": "borrado()"})) == 2


def test_extract_signatures_y_diff():
    src = "async def get_user(id: int, *, full: bool = False) -> dict:\n    return {}\n\ndef otra(x): ...\n"
    got = extract_py_signatures(src, {"get_user", "no_existe"})
    assert got == {"get_user": "get_user(id: int, *, full: bool=False) -> dict"}
    with pytest.raises(ContractError):
        extract_py_signatures("def (", {"a"})
    d = diff(spec(), spec("2", get_user="get_user() -> dict"))
    assert d["removed"] == ["list_users"] and d["changed"] == ["get_user"] and d["added"] == []
