"""AME-013: la intersección de ámbitos de red no depende del orden (conmutativa, asociativa, idempotente)."""
import itertools
import random

from app.skills.policy import combine

A = [{"host": "*.example.com", "methods": ["GET"]}]
B = [{"host": "api.example.com", "methods": ["GET"]}]


def test_exacto_con_comodin_en_ambos_ordenes():
    assert combine([A, B]) == combine([B, A]) == B


def test_comodines_anidados_gana_el_mas_estrecho():
    x = [{"host": "*.example.com", "methods": ["GET", "POST"]}]
    y = [{"host": "*.api.example.com", "methods": ["GET"]}]
    assert combine([x, y]) == combine([y, x]) == y


def test_disjuntos_y_metodos_disjuntos_dan_vacio():
    assert combine([A, [{"host": "other.org", "methods": ["GET"]}]]) == []
    assert combine([B, [{"host": "api.example.com", "methods": ["POST"]}]]) == []
    assert combine([[{"host": "*.example.com", "methods": ["GET"]}], [{"host": "example.com", "methods": ["GET"]}]]) == []


def test_none_neutro_y_vacio_absorbente():
    assert combine([None, None]) is None
    assert combine([None, B]) == combine([B, None]) == B
    assert combine([[], B]) == combine([B, []]) == []


def test_leyes_con_casos_generados():
    rnd = random.Random(13)
    hosts = ["a.example.com", "*.example.com", "*.api.example.com", "x.api.example.com", "other.org", "*.org"]
    verbos = ["GET", "POST", "PUT"]

    def sc():
        return [{"host": h, "methods": sorted(rnd.sample(verbos, rnd.randint(1, 3)))} for h in rnd.sample(hosts, rnd.randint(1, 4))]
    for _ in range(200):
        a, b, c = sc(), sc(), sc()
        assert combine([a, b]) == combine([b, a])
        assert combine([combine([a, b]), c]) == combine([a, combine([b, c])]) == combine([a, b, c])
        assert combine([a, a]) == combine([a, a, a])
        for perm in itertools.permutations([a, b, c]):
            assert combine(list(perm)) == combine([a, b, c])
