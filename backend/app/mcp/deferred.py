"""
deferred.py — Carga diferida de herramientas con una herramienta de búsqueda (Fase 13 · H3).

En lugar de volcar todos los esquemas al modelo, se le anuncian solo los NOMBRES (bloque estable) y una herramienta virtual
`buscar_herramientas(consulta, max)` que devuelve nombre + descripción + esquema completo de las encontradas y las «carga».
Modos de consulta: `select:a,b` (nombres exactos), palabras sueltas y `+término` (obligatorio).

Reglas: las políticas de `config/tool_routing.yaml` se aplican igual (escritura y servidores excluidos fuera; web solo con URL en
el mensaje del usuario). Llamar a una herramienta NO cargada no la ejecuta: devuelve un error que pide buscarla primero. Si una
búsqueda no encuentra nada, la primera vez se ofrece la lista completa de nombres (se falla hacia cargar más, no hacia ocultar).
Los tipos mal formados se corrigen con `agent/coerce.py`; si siguen mal (o falta un obligatorio) se devuelve el error (máx. 3 reintentos por
herramienta y 8 globales); agotarlos NUNCA permite ejecutar con argumentos inválidos.
NO verificado con modelos reales: la tasa de uso correcta de `buscar_herramientas` en 7–27B se mide con `eval/tools/ondemand.py`.
"""
from __future__ import annotations

import difflib
import json

from app.mcp import tool_select as ts

SEARCH_NAME = "buscar_herramientas"
MAX_RETRIES = 3
MAX_INVALID_TOTAL = 8   # V2-HAR-01: presupuesto de llamadas inválidas por TURNO (new_turn() lo reinicia); el éxito no lo resetea


class DeferredToolbox:
    def __init__(self, all_tools, user_prompt: str = "", cfg: dict | None = None):
        self.cfg = cfg or ts.load_routing()
        self.available = {t.name: t for t in ts.eligible(all_tools, user_prompt, self.cfg)}
        self.loaded: dict[str, object] = {n: self.available[n] for n in self.cfg["always_load"] if n in self.available}
        self._listed_all = False
        self._late: set[str] = set()      # AND-84: herramientas nuevas a mitad de sesión: buscables, pero fuera del anuncio estable
        self._type_fails: dict[str, int] = {}
        self._invalid_total = 0
        # Reglas de política ya aplicadas con el mensaje del usuario: la búsqueda no las vuelve a evaluar con la consulta.
        self._search_cfg = {**self.cfg, "web_tool_hints": [], "write_tools": self.cfg["write_tools"], "excluded_servers": self.cfg["excluded_servers"]}

    def new_turn(self) -> None:
        """El presupuesto de argumentos inválidos es POR TURNO: una caja congelada que se reutiliza entre turnos no arrastra
        los fallos de turnos anteriores (bloqueaban incluso llamadas válidas)."""
        self._type_fails.clear()
        self._invalid_total = 0

    # ── lo que ve el modelo ───────────────────────────────────────────────
    def announce(self) -> str:
        """Bloque estable (solo nombres y pista); no cambia al cargar herramientas, para no invalidar la caché del prefijo."""
        lines = []
        for n in sorted(self.available):
            if n in self._late:
                continue
            hint = ts._hint(self.available[n])
            lines.append(f"- {n}" + (f" ({hint})" if hint else ""))
        return "\n".join(lines)

    def add_late(self, all_tools, user_prompt: str = "") -> list[str]:
        """AND-84: una herramienta que aparece a mitad de sesión NO entra en el anuncio (no se reescribe el prefijo): queda solo
        disponible por `buscar_herramientas`. Se le aplica la misma política de elegibilidad. Devuelve los nombres añadidos."""
        nuevas = []
        for t in ts.eligible(all_tools, user_prompt, self.cfg):
            if t.name not in self.available:
                self.available[t.name] = t
                self._late.add(t.name)
                nuevas.append(t.name)
        return nuevas

    def loaded_tools(self) -> list:
        return list(self.loaded.values())

    # ── búsqueda ──────────────────────────────────────────────────────────
    def search(self, query: str, max_results: int = 5) -> str:
        q = (query or "").strip()
        try:
            max_results = int(max_results or 5)
        except (TypeError, ValueError):
            max_results = 5   # «max» no numérico del modelo: valor por defecto, nunca una excepción
        max_results = max(1, min(max_results, 10))
        found: list = []
        if q.lower().startswith("select:"):
            for n in [x.strip() for x in q[7:].split(",") if x.strip()]:
                if n in self.available:
                    found.append(self.available[n])
        else:
            required = [ts._stem(w) for w in ts._split(" ".join(w[1:] for w in q.split() if w.startswith("+")))]
            words = " ".join(w.lstrip("+") for w in q.split())
            ranked = ts.rank(list(self.available.values()), words, self._search_cfg)
            for _, t in ranked:
                if required:
                    blob = {ts._stem(x) for x in ts._split(f"{t.name} {getattr(t, 'description', '')} {ts._hint(t)}")}
                    if not all(r in blob for r in required):
                        continue
                found.append(t)
        found = found[:max_results]
        if not found:
            if not self._listed_all and self.available:
                self._listed_all = True
                return ("No encontré herramientas para esa consulta. Estas son TODAS las disponibles (pide una con "
                        f"select:nombre):\n{self.announce()}")
            return "No encontré herramientas para esa consulta."
        out = []
        for t in found:
            self.loaded[t.name] = t
            out.append(json.dumps({"name": t.name, "description": (getattr(t, "description", "") or "")[:300],
                                   "input_schema": getattr(t, "input_schema", None) or {}}, ensure_ascii=False))
        return "Herramientas cargadas (ya puedes llamarlas):\n" + "\n".join(out)

    # ── llamadas ──────────────────────────────────────────────────────────
    def check_call(self, name: str) -> str | None:
        """None si se puede ejecutar; si no, el mensaje de error para el modelo."""
        if name in self.loaded:
            return None
        if name in self.available:
            return f"La herramienta «{name}» aún no está cargada: usa {SEARCH_NAME} primero (p. ej. select:{name})."
        cerca = difflib.get_close_matches(str(name), list(self.available), n=1, cutoff=0.75)       # AND-46: solo sugerencia, nunca se ejecuta
        sug = f" ¿Quisiste decir «{cerca[0]}»?" if cerca else ""
        return f"No existe la herramienta «{name}».{sug} Usa {SEARCH_NAME} para buscarla."

    def prepare_args(self, name: str, args: dict) -> tuple[dict, str | None]:
        """Coerción y validación; devuelve (args, error). V2-HAR-01: argumentos inválidos NUNCA se ejecutan. Agotar los
        reintentos (por herramienta o global) cambia el mensaje a terminal, no relaja la validación; el éxito no resetea nada."""
        from app.providers.tool_arguments import coerce_args, suggestion_text, validate_args
        tool = self.loaded.get(name)
        schema = (getattr(tool, "input_schema", None) or {}) if tool else {}
        if self._invalid_total >= MAX_INVALID_TOTAL:
            return args, ("Presupuesto de argumentos inválidos agotado en este turno: no se ejecuta la herramienta. "
                          "No reintentes; explica al usuario qué falta.")
        if not isinstance(schema, dict) or not schema:
            return args, None
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        _c = coerce_args(name, schema, args or {}) if props else None
        fixed = _c.args if _c else dict(args or {})
        problems = [f"falta el argumento obligatorio «{r}»" for r in (schema.get("required") or []) if r not in fixed]
        if schema.get("additionalProperties") is False:
            problems += [f"argumento desconocido «{k}»" + (f" (¿quisiste decir «{c[0]}»?)" if (c := difflib.get_close_matches(str(k), list(props), n=1, cutoff=0.75)) else "")
                         for k in {**(args or {}), **fixed} if k not in props]
        problems += validate_args(name, schema, fixed)
        if _c is not None and _c.suggestions and problems:
            problems.append(suggestion_text(_c.suggestions))
        if not problems:
            return fixed, None
        self._type_fails[name] = self._type_fails.get(name, 0) + 1
        self._invalid_total += 1
        detalle = "; ".join(problems)
        if self._type_fails[name] <= MAX_RETRIES:
            return fixed, "Argumentos inválidos: " + detalle + ". Corrígelos y vuelve a llamar."
        return fixed, ("Argumentos inválidos y reintentos agotados para «" + name + "»: " + detalle +
                       ". La herramienta NO se ejecuta; no reintentes, pide al usuario los datos.")

    def search_tool_description(self) -> str:
        return (f'- "{SEARCH_NAME}": Busca herramientas por palabras y las carga para poder usarlas. Acepta palabras sueltas, '
                f'`+término` (obligatorio) o `select:nombre1,nombre2`. | parámetros: consulta (string), max (integer)')
