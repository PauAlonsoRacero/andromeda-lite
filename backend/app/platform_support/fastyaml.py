"""PyYAML con libyaml (CSafeLoader) cuando existe: la carga de plugins y skills es ~10x más rápida que con el cargador puro Python.

Mismo contrato que `yaml.safe_load` (mismos tipos y mismas excepciones `yaml.YAMLError`); sin libyaml usa `SafeLoader`.
"""
from __future__ import annotations

import yaml

_Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def safe_load(stream):
    """Equivalente a `yaml.safe_load`, con el cargador en C si está disponible."""
    return yaml.load(stream, Loader=_Loader)  # noqa: S506  # nosec B506 — _Loader es CSafeLoader/SafeLoader: nunca construye objetos arbitrarios
