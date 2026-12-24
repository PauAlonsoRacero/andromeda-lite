"""eval/std — benchmarks PÚBLICOS (los mismos que publican los laboratorios) para modelos locales, en la misma escala.

Ver `docs/dev/lote-bench-escala.md`. Entradas: `python -m eval.std` (ejecutar), `python -m eval.std.datasets` (datos),
`python -m eval.scorecard` (marcador). Al importarse registra `std_<id>` en eval.harness_multi (`eval/std/puente_harness.py`).
"""
try:
    from eval.std.puente_harness import registrar as _registrar
    _registrar()
except Exception as _exc:                             # noqa: BLE001 — registrar nunca rompe quien importa eval.std
    print(f"AVISO: eval.std no pudo registrar sus suites en harness_multi: {type(_exc).__name__}: {_exc}")
