"""Reconoce órdenes explícitas sobre la memoria, independientemente del turno."""

import logging
import re

from app.observability import diagnostics as diag

logger = logging.getLogger("andromeda.memory.commands")


# ── Órdenes sobre la memoria ──────────────────────────────────────────────
# "Borra la memoria" / "olvida que me gusta el azul" se ejecutan de forma
# determinista, sin depender del modelo. En un registro real, el modelo intentó
# borrar usando el conector MCP "memory" (un grafo de conocimiento distinto, que
# no es lo que el usuario ve en Andromeda), falló tres veces por argumentos
# mal formados y aun así dijo que lo había hecho.
_BORRAR_TODO = re.compile(
    r"\b(borra|borrar|elimina|eliminar|limpia|limpiar|vacía|vacia|vaciar|resetea|olvida|"
    r"clear|delete|erase|wipe|reset|forget|lösche|löschen|vergiss|efface|effacer|oublie|"
    r"réinitialise)\b.{0,40}\b(memoria|memory|gedächtnis|erinnerung|speicher|mémoire|"
    r"todo lo que sabes|everything you know|todo sobre mí|everything about me)\b"
    r"|\b(olvida|olvídalo|forget|vergiss|oublie)\s+(todo|everything|alles|tout)\b"
    r"|清除.{0,6}记忆|删除.{0,6}记忆|忘记所有",
    re.IGNORECASE)
# Olvidar algo CONCRETO. Se comprueba antes que "borrar todo": en un registro
# real, "podrías eliminar de memoria que me gusta el color negro?" borró TODA la
# memoria (3 datos y 8 recuerdos) porque solo se probaba el patrón general.
# Olvido con sustitución (30-nov): también la orden en catalán («oblida que…», «oblida't de…»), que antes no se reconocía.
_OLVIDAR = re.compile(
    r"\b(olvida|olvídate de|oblida't de|oblida|forget|vergiss|oublie)\s+(que|lo de|allò de|that|about|dass)?\s*(?P<x>.{3,160})"
    r"|\b(borra|borrar|elimina|eliminar|quita|quitar|remove|delete|erase|lösche|efface|supprime)\b"
    r".{0,25}?\b(de|from|aus|de la|de ta)\s+(la\s+|tu\s+|mi\s+|the\s+|your\s+|my\s+|deinem\s+)?"
    r"(memoria|memory|gedächtnis|mémoire)\b[\s,:]*(que|that|dass|lo de|the fact that)?\s*(?P<y>.{3,160})",
    re.IGNORECASE)


def is_memory_command(prompt: str) -> bool:
    """¿El mensaje es una orden sobre la memoria? Entonces no se extraen datos
    de él: se guardaba "me gusta el color negro" al pedir justo olvidarlo."""
    t = (prompt or "").strip()
    return bool(_OLVIDAR.search(t) or _BORRAR_TODO.search(t))


async def execute_memory_command(prompt: str, memory_profile, memory_store, incognito: bool) -> tuple[str, str] | None:
    """Ejecuta órdenes explícitas sobre la memoria. Devuelve qué se hizo."""
    if incognito or not prompt:
        return None
    texto = prompt.strip()

    m = _OLVIDAR.search(texto)
    objetivo_previo = ((m.group("x") or m.group("y") or "") if m else "").strip(" .!?¿¡")
    # Solo es "concreto" si queda algo con contenido tras la orden (no
    # "olvida todo" ni "borra la memoria por favor").
    # Palabras que no son un "algo concreto": si solo queda esto tras la orden
    # ("vergiss alles in deinem Gedächtnis", "olvida todo lo de tu memoria"), es
    # borrar todo, no olvidar un dato.
    _relleno = {"todo", "toda", "todos", "everything", "all", "alles", "tout", "lo", "de", "del",
                "en", "in", "tu", "ta", "la", "el", "my", "your", "mi", "deinem", "deine", "que",
                "sabes", "know", "memoria", "memory", "gedächtnis", "mémoire", "please", "por",
                "favor", "porfavor", "hay", "is", "there", "about", "me", "sobre", "mí"}
    _concreto = [w for w in re.findall(r"[a-záéíóúñüäöß]{2,}", objetivo_previo.lower())
                 if w not in _relleno]
    if m and objetivo_previo and _concreto:
        objetivo = re.split(r"[?¿!]|\b(lo odio|i hate it|por favor|please)\b", objetivo_previo)[0].strip(" .,")
        borradas = memory_profile.forget_matching(objetivo) if memory_profile is not None else []
        if memory_store is not None:
            try:
                # AUD-MEM-03: mismo criterio que el perfil (ranking.mentions) y TAMBIÉN lo sustituido y sin tope de 200: antes
                # bastaba una palabra de > 3 letras («gusta» borraba todos los gustos), lo sustituido sobrevivía y volvía en
                # las preguntas históricas, y con más de 200 recuerdos los antiguos no se miraban.
                # Olvido con sustitución (DECISIONES 30-nov): lo que trae «ya no X, ahora Y» se reescribe con lo vigente.
                textos = [*borradas, *(a for a, _ in getattr(memory_profile, "last_rewrites", None) or [])]
                await memory_store.forget_matching(objetivo, textos)
            except Exception as exc:                      # noqa: BLE001
                logger.debug(f"No se pudo filtrar el almacén: {exc}")
        if borradas:
            vig = [d for _, d in getattr(memory_profile, "last_rewrites", None) or []]
            notice = ("HECHO: se ha olvidado de la memoria de Andromeda: "
                       + "; ".join(borradas) + ". "
                       + (("Se conserva lo vigente: " + "; ".join(vig) + ". ") if vig else "")
                       + "Confírmaselo al usuario brevemente.")
        else:
            notice = (f"No había nada en la memoria de Andromeda sobre «{objetivo}». "
                       "Díselo al usuario brevemente.")
        diag.log("memory", f"olvidar «{objetivo}»: {len(borradas)} datos",
                 data={"borrados": borradas}, level="success")
        return "forgot", notice
    if _BORRAR_TODO.search(texto):
        n_perfil = memory_profile.clear_facts() if memory_profile is not None else 0
        n_store = 0
        if memory_store is not None:
            try:
                n_store = await memory_store.clear()
            except Exception as exc:                      # noqa: BLE001
                logger.debug(f"No se pudo vaciar el almacén: {exc}")
        notice = (
            f"HECHO: la memoria de Andromeda YA SE HA BORRADO ({n_perfil} datos del perfil y "
            f"{n_store or 0} recuerdos). Confírmaselo al usuario en una frase. Las notas que "
            "escribió a mano en Ajustes se han conservado. NO uses ninguna herramienta para esto.")
        diag.log("memory", f"memoria borrada: {n_perfil} datos + {n_store or 0} recuerdos",
                 level="success")
        return "cleared", notice

    return None
