import pytest
from app.core.m12_rag import run_aggregation


@pytest.mark.parametrize("code", ["result = 10**10**10", "result = 1 << 99999999999", "while True:\n    pass"])
def test_agregacion_rechaza_dos(code):
    with pytest.raises(PermissionError):
        run_aggregation(code, {"a": "x"})
