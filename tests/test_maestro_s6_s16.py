"""Maestro 10/11 · S6 (X-Forwarded-For falsificable) y S16 (nombres de clave que inyectan entorno)."""
from types import SimpleNamespace

import pytest


def _req(client_host, xff=None):
    headers = {"X-Forwarded-For": xff} if xff else {}
    return SimpleNamespace(headers=headers, client=SimpleNamespace(host=client_host))


def _mw():
    from app.middleware import RateLimitMiddleware
    return RateLimitMiddleware.__new__(RateLimitMiddleware)


def test_s6_ignora_x_forwarded_for_de_un_cliente_cualquiera(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_TRUSTED_PROXIES", raising=False)
    assert _mw()._get_ip(_req("127.0.0.1", "1.2.3.4")) == "127.0.0.1"


def test_s6_lo_acepta_solo_de_un_proxy_declarado(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_TRUSTED_PROXIES", "172.18.0.2, 10.0.0.5")
    assert _mw()._get_ip(_req("172.18.0.2", "9.9.9.9, 172.18.0.2")) == "9.9.9.9"
    assert _mw()._get_ip(_req("8.8.8.8", "9.9.9.9")) == "8.8.8.8"


@pytest.mark.parametrize("nombre", ["PATH", "LD_PRELOAD", "DYLD_INSERT_LIBRARIES", "NODE_OPTIONS", "PYTHONPATH",
                                    "PYTHONSTARTUP", "BASH_ENV", "HOME", "GOPATH", "HTTPS_PROXY", "ANDROMEDA_ALLOW_SHELL", "npm_config_registry", "bad name", "x;rm", "", "A" * 200])
def test_s16_nombres_peligrosos_o_invalidos_se_rechazan(nombre):
    from app.mcp import secrets_store
    with pytest.raises(ValueError):
        secrets_store.validate_key_name(nombre)


@pytest.mark.parametrize("nombre", ["BRAVE_API_KEY", "GITHUB_TOKEN", "OPENAI_API_KEY", "Notion_Token"])
def test_s16_nombres_normales_se_aceptan(nombre):
    from app.mcp import secrets_store
    assert secrets_store.validate_key_name(nombre) == nombre


def test_s16_set_key_valida_el_nombre():
    from app.mcp import secrets_store
    with pytest.raises(ValueError):
        secrets_store.set_key("LD_PRELOAD", "/tmp/x.so")


def test_s16_entorno_del_conector_no_acepta_variables_de_carga():
    from app.mcp.protocol import build_child_env
    env = build_child_env({"GITHUB_TOKEN": "t", "LD_PRELOAD": "/tmp/x.so", "NODE_OPTIONS": "--require /tmp/x.js",
                           "DYLD_INSERT_LIBRARIES": "/tmp/x.dylib"}, source={"PATH": "/usr/bin"})
    assert env["GITHUB_TOKEN"] == "t" and env["PATH"] == "/usr/bin"
    assert not {"LD_PRELOAD", "NODE_OPTIONS", "DYLD_INSERT_LIBRARIES"} & set(env)
