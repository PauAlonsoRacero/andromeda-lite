"""CLI: `python -m app.skills validate <skill>` / `validate-plugin <plugin>` — validan con las reglas del estándar y de ECO-03."""
from __future__ import annotations

import sys

from app.skills import spec


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "validate-plugin":
        from app.skills.plugin_spec import validate_plugin
        r = validate_plugin(argv[1])
        for e in r["errors"]:
            print("ERROR  ", e)
        for w in r["warnings"]:
            print("aviso  ", w)
        print("OK" if r["ok"] else "INVÁLIDO")
        return 0 if r["ok"] else 1
    if len(argv) != 2 or argv[0] != "validate":
        print("uso: python -m app.skills validate <carpeta-de-la-skill> | validate-plugin <carpeta-del-plugin>")
        return 2
    r = spec.validate_folder(argv[1])
    for e in r["errors"]:
        print("ERROR  ", e)
    for w in r["warnings"]:
        print("aviso  ", w)
    if r.get("scripts"):
        print("scripts (no se ejecutan por defecto):", ", ".join(r["scripts"]))
    print("OK" if r["ok"] else "INVÁLIDA")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
