"""context/editor.py — ContextEditor: borrado selectivo y compactación v2 (P45, sobre los primitivos de context/compact.py).

Orden (config/context.yaml):
 1) por encima de trigger_ratio·num_ctx → borrar resultados antiguos de herramientas (keep_last, exclusiones, marcador);
    si no se ahorra al menos `clear_at_least_tokens`, NO se aplica (romper el prefijo para nada no compensa);
 2) si sigue por encima → resumir lo antiguo en 5 secciones dentro de <summary>…</summary>, con `num_ctx` SIEMPRE en la
    llamada, de forma incremental (summary_so_far + lo nuevo; nunca el resumen del resumen), como mensaje de sistema;
 3) último recurso → truncar por prioridad (jamás el sistema ni el mensaje actual).
Antes de borrar o resumir, si hay herramientas de memoria y el turno tiene contenido relevante, se avisa al modelo
(«guarda en memoria lo que deba sobrevivir») y se le concede UNA ronda.
"""
from __future__ import annotations

import fnmatch
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable


from app.platform_support.fastyaml import safe_load
from app.platform_support.paths import bundle_config

RAIZ = bundle_config().parent
SECCIONES = ("tarea", "estado", "descubrimientos", "siguientes_pasos", "preservar")
DEFAULTS = {"trigger_ratio": 0.70, "trigger_tokens": None,
            "clear_tool_results": {"keep_last": 2, "clear_at_least_tokens": 400, "exclude_tools": ["memory_*"],
                                   "clear_inputs": False,
                                   "placeholder": "[resultado de {tool}({args}) eliminado para ahorrar contexto; vuelve a ejecutarla si lo necesitas]"},
            "summarize": {"keep_recent_messages": 4, "summary_sections": list(SECCIONES), "max_tokens": 350, "model_level": "fast"}}
def _prompt_aviso() -> str:
    from app.observability.prompt_versions import text                      # P52: versionado por id
    return text("contexto.aviso_memoria", AVISO_MEMORIA)


AVISO_MEMORIA = ("Voy a resumir la parte antigua de la conversación para ahorrar contexto. Si hay algo que deba sobrevivir "
                 "(decisiones, datos del usuario), guárdalo ahora en memoria con tus herramientas de memoria.")


def load_config(path: Path | None = None) -> dict:
    try:
        d = safe_load((path or RAIZ / "config" / "context.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        d = {}
    cfg = json.loads(json.dumps(DEFAULTS))
    for k, v in d.items():
        cfg[k] = {**cfg[k], **v} if isinstance(cfg.get(k), dict) and isinstance(v, dict) else v
    return cfg


def _est(m: dict) -> int:
    return int(len(str(m.get("content", ""))) / 3.2) + 4


def tokens(messages: list[dict]) -> int:
    return sum(_est(m) for m in messages)


Summarizer = Callable[[str, list[dict], dict], Awaitable[str]]       # (resumen previo, mensajes, options) → texto


@dataclass
class EditResult:
    messages: list[dict]
    tokens_antes: int
    tokens_despues: int
    cambios: list[str] = field(default_factory=list)
    rompio_prefijo: bool = False
    pedir_ronda_memoria: bool = False


class ContextEditor:
    def __init__(self, num_ctx: int, cfg: dict | None = None, summarizer: Summarizer | None = None,
                 summary_so_far: str = "", has_memory_tools: bool = False, archive=None):
        self.archive = archive                      # AND-80: (herramienta, texto) → artifact_id; con él el marcador es recuperable por id
        self.num_ctx, self.cfg = num_ctx, cfg or load_config()
        self.summarizer, self.summary_so_far, self.has_memory_tools = summarizer, summary_so_far, has_memory_tools
        self._memoria_avisada = False

    def _limite(self) -> int:
        t = self.cfg.get("trigger_tokens")
        return int(t) if t else int(self.num_ctx * float(self.cfg["trigger_ratio"]))

    # ① borrar resultados antiguos ─────────────────────────────────────────────────────────────────
    def _clear(self, msgs: list[dict]) -> tuple[list[dict], list[str]]:
        """AND-80: delega en `compact.clear_old_tool_results` (UNA implementación del enmascarado: mismo reconocimiento de marcadores,
        ids de artefacto y ahorro mínimo). Aquí solo se aportan la política del yaml (keep_last, exclusiones, texto del marcador)."""
        from app.context import compact as C
        c = self.cfg["clear_tool_results"]
        excl = c.get("exclude_tools") or []

        def render(nombre: str, args, texto: str, aid) -> str:
            resumen_args = ", ".join(f"{k}={str(v)[:30]}" for k, v in list(args.items())[:3]) if isinstance(args, dict) else ""
            base = c["placeholder"].format(tool=nombre, args=resumen_args)
            return base + (f" (recupérala con read_tool_result(id=\"{aid}\"))" if aid else "")

        out, info = C.clear_old_tool_results(
            msgs, keep_last=int(c["keep_last"]), min_chars=0, refetchable=lambda _n: True, archive=self.archive,
            exclude=lambda n: any(fnmatch.fnmatch(n, p) for p in excl), render=render,
            est=lambda t: int(len(t) / 3.2), min_saving_tokens=int(c["clear_at_least_tokens"]))
        if not info["cleared"]:
            return msgs, []                                  # nada que borrar o no compensa romper el prefijo
        if c.get("clear_inputs"):
            for i, m in enumerate(msgs):
                if m.get("role") == "tool" and out[i] is not m and out[i].get("content") != m.get("content") \
                        and i > 0 and out[i - 1].get("role") == "assistant" and out[i - 1].get("tool_calls"):
                    out[i - 1] = {**out[i - 1], "tool_calls": [{"function": {"name": (tc.get("function") or {}).get("name"), "arguments": {}}}
                                                               for tc in out[i - 1]["tool_calls"]]}
        cambios = [f"borrado resultado de {str(m.get('name') or m.get('tool_name') or 'herramienta')}"
                   for m, n in zip(msgs, out, strict=False) if m.get("content") != n.get("content")]
        return out, cambios

    # ② resumir lo antiguo ────────────────────────────────────────────────────────────────────────
    async def _summarize(self, msgs: list[dict]) -> tuple[list[dict], list[str]]:
        s = self.cfg["summarize"]
        sistema = [m for m in msgs if m.get("role") == "system"]
        resto = [m for m in msgs if m.get("role") != "system"]
        keep = max(1, int(s["keep_recent_messages"]))
        antiguos, recientes = resto[:-keep], resto[-keep:]
        antiguos = [m for m in antiguos if "<summary>" not in str(m.get("content", ""))]   # nunca el resumen del resumen
        if not antiguos or self.summarizer is None:
            return msgs, []
        opciones = {"num_ctx": self.num_ctx, "num_predict": int(s["max_tokens"]), "temperature": 0}
        texto = await self.summarizer(self.summary_so_far, antiguos, opciones)
        self.summary_so_far = texto
        bloque = {"role": "system", "content": "<summary>\n" + texto.strip() + "\n</summary>"}
        return sistema + [bloque] + recientes, [f"resumidos {len(antiguos)} mensajes"]

    # ③ truncar por prioridad ─────────────────────────────────────────────────────────────────────
    def _truncate(self, msgs: list[dict]) -> tuple[list[dict], list[str]]:
        actual = len(msgs) - 1
        out, quitados = list(msgs), 0
        i = 0
        while tokens(out) > self.num_ctx and i < len(out) - 1:
            if out[i].get("role") == "system" or i == len(out) - 1 or (i == actual):
                i += 1
                continue
            out.pop(i)
            quitados += 1
        return out, ([f"truncados {quitados} mensajes antiguos"] if quitados else [])

    def dry_run(self, messages: list[dict]) -> dict:
        antes = tokens(messages)
        tras, cambios = (self._clear(messages) if antes > self._limite() else (messages, []))
        return {"tokens_antes": antes, "tokens_despues": tokens(tras), "cambios": cambios,
                "superaria_umbral": tokens(tras) > self._limite()}

    async def apply(self, messages: list[dict], *, turn_has_relevant: bool = False) -> EditResult:
        antes = tokens(messages)
        if antes <= self._limite():
            return EditResult(messages, antes, antes)
        if self.has_memory_tools and turn_has_relevant and not self._memoria_avisada:
            self._memoria_avisada = True                    # UNA ronda para guardar lo importante
            return EditResult(messages + [{"role": "user", "content": _prompt_aviso()}], antes, antes, ["aviso de memoria"],
                              pedir_ronda_memoria=True)
        out, cambios = self._clear(messages)
        if tokens(out) > self._limite():
            out, c2 = await self._summarize(out)
            cambios += c2
        if tokens(out) > self.num_ctx:
            out, c3 = self._truncate(out)
            cambios += c3
        from app.context.compact import first_change
        corte = first_change(messages, out) if out is not messages else len(messages)
        return EditResult(out, antes, tokens(out), cambios, rompio_prefijo=corte < len(messages) - 1)
