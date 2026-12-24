"""eval/andromeda_suites/skills.py — Skills: ¿se activa la skill correcta por su descripción, se usa y sale bien?

Dos partes:
1. Activación (DETERMINISTA, igual para todos los modelos): el selector REAL (`SkillRegistry.match`, vía
   `app.skills.evaluate.activation`) sobre todos los escenarios `eval/skills/*.jsonl` con las skills de `config/skills/`.
   Debe/no debe activarse. Va en `submetricas.activacion_router` (no depende del modelo).
2. Uso y resultado (MODELO): casos inventados `datos/skills_casos.json`; la skill se inyecta como en producción
   (`prompt_builder.add_skill`) y la respuesta pasa comprobaciones deterministas. Un caso cuenta si la skill elegida es la
   esperada (o ninguna, cuando no toca) Y todas sus comprobaciones pasan. Es la puntuación principal.
"""
from __future__ import annotations

import time
from pathlib import Path

from eval.andromeda_suites.comun import cargar_datos, comprobar_texto, inf, llamar, resultado
from eval.std.registry import Benchmark, registrar
from eval.std.stats import resumen_binario

RAIZ = Path(__file__).resolve().parents[2]


def registro_skills(directorio: Path | None = None):
    from app.skills.loader import SkillRegistry
    reg = SkillRegistry(directorio or RAIZ / "config" / "skills")
    reg.reload()
    return reg


def activacion_router(reg) -> dict:
    from app.skills import evaluate
    ok = n = 0
    por_skill = {}
    for p in sorted((RAIZ / "eval" / "skills").glob("*.jsonl")):
        casos = evaluate.load(p.stem)
        if not casos or p.stem not in reg.skills:
            continue
        r = evaluate.activation(reg, p.stem, casos)
        aciertos = round(r["activacion_correcta"] * r["casos"])
        ok, n = ok + aciertos, n + r["casos"]
        por_skill[p.stem] = r["activacion_correcta"]
    return {**resumen_binario([True] * ok + [False] * (n - ok)), "por_skill": por_skill, "independiente_del_modelo": True}


def skill_elegida(reg, consulta: str) -> tuple[str | None, str]:
    from app.core.prompt_builder import PromptParts, add_skill
    parts = PromptParts()
    add_skill(parts, consulta, reg)
    return parts.meta.get("skill_used"), parts.skill


async def run_skills(b, ctx) -> dict:
    from eval.std.runners import no_disponible
    t0 = time.monotonic()
    try:
        reg = registro_skills(ctx.opciones.get("skills_dir"))
    except Exception as exc:                          # noqa: BLE001
        return no_disponible(b, ctx, f"no se pudieron cargar las skills: {type(exc).__name__}")
    filas, infs = [], []
    nombres = {s.id: s.name for s in reg.skills.values()}
    for c in cargar_datos("skills_casos.json"):
        usada, cuerpo = skill_elegida(reg, c["consulta"])
        esperada = nombres.get(c["skill"], c["skill"]) if c["skill"] else None
        activ_ok = usada == esperada
        msgs = ([{"role": "system", "content": cuerpo}] if cuerpo else []) + [{"role": "user", "content": c["consulta"]}]
        rep, dt = await llamar(ctx, msgs)
        infs.append(inf(rep, dt))
        chk = [comprobar_texto(k, getattr(rep, "content", "") or "") for k in c["comprobaciones"]]
        filas.append({"id": c["id"], "ok": activ_ok and all(chk), "activacion_ok": activ_ok, "comprobaciones_ok": sum(chk),
                      "comprobaciones": len(chk)})
    sub = {"activacion_router": activacion_router(reg),
           "activacion_en_casos": resumen_binario(f["activacion_ok"] for f in filas),
           "resultado_si_se_activa": resumen_binario(f["comprobaciones_ok"] == f["comprobaciones"] for f in filas)}
    return resultado(b, ctx, filas, infs, t0, sub=sub,
                     avisos=["La activación la decide el selector de Andromeda (determinista), no el modelo.",
                             "Casos inventados y pocos: IC ancho; sirve para comparar modelos entre sí, no como cifra absoluta."])


registrar(Benchmark("skills", "Skills: activación, uso y resultado", "andromeda", "extensiones", "casos superados",
                    "skill inyectada como en producción + comprobaciones deterministas", {"rapido": 6, "estandar": 6, "completo": 6},
                    20, en_rapido=True, requiere=("config/skills",), ejecutar=run_skills))
