"""Hallazgos de bandit corregidos (5-dic): hashes no criptográficos y sandbox de agregación."""
import hashlib

import pytest

from app.core.m12_rag import run_aggregation


def test_hash_de_cache_no_cambia():
    # usedforsecurity=False no altera el resultado: las claves de caché/huellas existentes siguen valiendo.
    assert hashlib.md5(b"hola", usedforsecurity=False).hexdigest() == hashlib.md5(b"hola").hexdigest()
    assert hashlib.sha1(b"hola", usedforsecurity=False).hexdigest() == hashlib.sha1(b"hola").hexdigest()


@pytest.mark.parametrize("code", [
    'result = ("{0._" + "_class__}").format(1)',        # dunder construido en ejecución
    "result = docs.__class__",
    "result = [c for c in ().__class__.__mro__]",
    "result = (lambda: 1).__globals__",
    "_x = 1",
    "class A: pass",
    "result = '{0.real}'.format_map({'0': 1})",
    "result = (",                                        # sintaxis rota
])
def test_sandbox_agregacion_rechaza_evasiones(code):
    with pytest.raises(PermissionError):
        run_aggregation(code, {"a": "x"})


def test_sandbox_agregacion_sigue_funcionando():
    docs = {"a": "hola", "b": "hola hola", "c": "x"}
    assert run_aggregation("result = sorted(k for k, v in docs.items() if 'hola' in v)", docs)["result"] == ["a", "b"]
    assert run_aggregation("result = max(len(v) for v in docs.values())", docs)["result"] == 9
