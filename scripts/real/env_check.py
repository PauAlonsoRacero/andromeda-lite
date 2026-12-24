"""env_check (R1): comprueba que el equipo está listo para las pruebas reales y recomienda 3 modelos (pequeño/mediano/grande)."""
from __future__ import annotations

import argparse
import re
import shutil
import socket
import sys
from pathlib import Path

from scripts.real import rt

MODULE = {"name": "env_check", "profiles": ["quick", "full"], "needs": ["ollama"], "est_minutes": {"quick": 0.2, "full": 0.5},
          "help": "Comprueba Ollama (>=0.12.11 para logprobs), modelos (digest, cuantización, ventana), RAM/CPU/GPU, disco, puertos, Python/Node y recomienda 3 modelos."}


def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _ver(cmd: list[str]) -> str | None:
    out = rt._sh(cmd, 5)
    return out.splitlines()[0] if out else None


def _gpu() -> str:
    if sys.platform == "darwin":
        cpu = rt.cpu_name()
        return f"{cpu} (GPU integrada, memoria unificada)" if "Apple" in cpu else (rt._sh(["system_profiler", "SPDisplaysDataType"], 15).split("Chipset Model:")[-1].split("\n")[0].strip() or "desconocida")
    if shutil.which("nvidia-smi"):
        return rt._sh(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], 5) or "NVIDIA (sin datos)"
    return "no detectada"


def recommend(ram: float | None, installed: set[str]) -> list[dict]:
    """Elige del catálogo del repo 3 modelos verificados con herramientas: pequeño (<=~4 GB), mediano (<=30 % RAM) y grande (<=60 % RAM)."""
    from app.core import model_catalog as mc
    ram = ram or 8.0

    def size(e):
        return float(e.get("size_gb") or e.get("params_b", 0) * 0.65)

    cands = [e for e in mc.CATALOG if e.get("verified", True) and mc.supports_tools(e["name"]) and "embed" not in e["name"].lower()]
    sm = min(4.5, ram * 0.25)
    budgets = [("pequeño", 0, sm), ("mediano", sm, ram * 0.35), ("grande", ram * 0.35, ram * 0.65)]
    out, used = [], set()
    for label, lo, hi in budgets:
        pool = [e for e in cands if lo < size(e) <= hi and e["name"] not in used]
        pool.sort(key=lambda e: (e["name"] in installed, e.get("params_b", 0), e.get("added", "")), reverse=True)
        if pool:
            e = pool[0]
            used.add(e["name"])
            out.append({"rango": label, "modelo": e["name"], "size_gb": round(size(e), 1), "contexto": e.get("context"),
                        "instalado": e["name"] in installed, "tags": e.get("tags"), "comando": f"ollama pull {e['name']}"})
        else:
            out.append({"rango": label, "modelo": None, "size_gb": None, "comando": f"(sin candidato en el catálogo para {label} con {ram} GB de RAM)"})
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m scripts.real.env_check", description=MODULE["help"])
    rt.add_common_args(p)
    args = p.parse_args(argv)
    env = rt.Env(args)
    rc = 0
    try:
        with rt.Run("env_check", args.out, fake=args.fake, seed=args.seed) as run:
            c = env.client
            run.meta(c, perfil=args.profile)
            ver = None
            try:
                ver = c.version()
                run.case("ollama.alcanzable", ok=True, metrics={}, detail=f"versión {ver} en {env.base}", raw=ver)
            except rt.OllamaError as e:
                run.case("ollama.alcanzable", ok=False, detail=f"no responde en {env.base}: {e}", raw=str(e))
                run.finding("alarma", "Ollama no responde. Instálalo (https://ollama.com/download) y arráncalo con `ollama serve` (o abre la app).")
                rc = 2
            if ver:
                ok = rt.parse_version(ver) >= rt.MIN_OLLAMA_LOGPROBS
                run.case("ollama.version>=0.12.11", ok=ok, detail=f"{ver} (mínimo 0.12.11 para logprobs)", raw=ver)
                if not ok:
                    run.finding("alarma", f"Ollama {ver} < 0.12.11: sin logprobs fiables. Actualiza: `brew upgrade ollama` o descarga la app nueva.")
            models, installed = [], set()
            if ver:
                try:
                    models = c.tags()
                except rt.OllamaError as e:
                    run.case("ollama.tags", ok=False, detail=str(e), raw=str(e))
            installed = {m.get("name") for m in models if m.get("name")}
            for m in models:
                nm = m.get("name")
                try:
                    sh = c.show(nm)
                except rt.OllamaError as e:
                    sh = {}
                    run.case(f"modelo.{nm}.show", ok=False, detail=str(e), raw=str(e))
                d = m.get("details") or sh.get("details") or {}
                info = sh.get("model_info") or {}
                ctx = next((int(v) for k, v in info.items() if str(k).endswith(".context_length") and isinstance(v, (int, float))), None)
                caps = sh.get("capabilities") or []
                row = {"digest": (m.get("digest") or "")[:12], "size_gb": round((m.get("size") or 0) / 2**30, 2), "quant": d.get("quantization_level"),
                       "familia": d.get("family"), "params": d.get("parameter_size"), "ventana_declarada": ctx, "capacidades": caps}
                run.case(f"modelo.{nm}", ok=True, metrics={"size_gb": row["size_gb"], "ventana": ctx or 0}, detail=str(row), raw=row, tags={"group": "modelos"})
                if ctx and ctx < 8192:
                    run.finding("aviso", f"{nm}: ventana declarada {ctx} < 8192; las pruebas de contexto largo se recortarán.")
                if "tools" not in caps and not args.fake:
                    run.finding("info", f"{nm} no declara «tools»: tool_calling/agente lo marcarán como no apto.")
            if not models and ver:
                run.finding("alarma", "No hay ningún modelo instalado: instala al menos uno (ver recomendaciones).")
                rc = rc or 2
            ram = rt.ram_gb()
            disk = shutil.disk_usage(Path.home())
            free = round(disk.free / 2**30, 1)
            run.case("hw.ram", ok=bool(ram), metrics={"ram_gb": ram or 0}, detail=f"{ram} GB · CPU {rt.cpu_name()} · GPU {_gpu()}", raw={"gpu": _gpu()}, tags={"group": "hardware"})
            run.case("hw.disco_libre", ok=(False if free < 5 else None), metrics={"libre_gb": free}, detail=f"{free} GB libres en $HOME", tags={"group": "hardware"})
            if free < 20:
                run.finding("aviso", f"Solo {free} GB libres: un modelo grande ocupa 15-40 GB.")
            for port, what in ((11434, "Ollama"), (8000, "backend Andromeda (por defecto)")):
                abierto = _port_open(port) if not args.fake else None
                run.case(f"puerto.{port}", ok=None, detail=f"{what}: {'en uso' if abierto else 'libre' if abierto is False else 'no comprobado (fake)'}", tags={"group": "puertos"})
            pyv, nodev = sys.version.split()[0], _ver(["node", "--version"])
            run.case("sw.python", ok=sys.version_info >= (3, 11), detail=f"Python {pyv}", tags={"group": "software"})
            run.case("sw.node", ok=bool(nodev), detail=f"Node {nodev or 'no encontrado (solo hace falta para R4/UI)'}", tags={"group": "software"})
            run.case("sw.ollama_cli", ok=None, detail=_ver(["ollama", "--version"]) or "CLI `ollama` no en PATH", tags={"group": "software"})
            ps = c.ps() if ver else []
            run.case("ollama.ps", ok=None, metrics={"cargados": len(ps)}, detail="; ".join(f"{x.get('name')} {round((x.get('size') or 0) / 2**30, 1)} GB (VRAM {round((x.get('size_vram') or 0) / 2**30, 1)})" for x in ps) or "ningún modelo cargado", raw=ps)
            if len(ps) > 1:
                run.finding("aviso", "Hay varios modelos cargados: la memoria ocupada falsea ollama_perf. Descárgalos con `ollama stop <modelo>`.")
            recs = recommend(ram, installed)
            lines = []
            for r in recs:
                run.case(f"recomendado.{r['rango']}", ok=None, detail=f"{r['modelo']} ({r['size_gb']} GB) {'ya instalado' if r.get('instalado') else r['comando']}", raw=r, tags={"group": "recomendados"})
                lines.append(f"| {r['rango']} | {r['modelo']} | {r['size_gb']} | {'sí' if r.get('instalado') else 'no'} | `{r['comando']}` |")
            run.section("Modelos recomendados (según catálogo del repo y tu RAM)", "| rango | modelo | GB | instalado | comando |\n|---|---|---|---|---|\n" + "\n".join(lines))
            faltan = [r for r in recs if r.get("modelo") and not r.get("instalado")]
            if faltan:
                run.finding("aviso", "Para una comparación pequeño/mediano/grande te faltan: " + "; ".join(f"`{r['comando']}`" for r in faltan))
            if len(installed) == 1:
                run.finding("info", "Con un solo modelo no hay comparación entre modelos: instala los recomendados.")
            run.summary({"ollama_version": ver, "modelos": sorted(installed), "ram_gb": ram, "disco_libre_gb": free, "recomendados": recs})
        print(f"[env_check] → {run.out / 'env_check.md'}")
        return 1 if any(cc["ok"] is False for cc in run.cases) and rc == 0 else rc
    finally:
        env.close()


if __name__ == "__main__":
    sys.exit(main())
