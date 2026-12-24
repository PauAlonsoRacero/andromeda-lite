"""turn_log.py — trabajo de cada paso guardado en disco, para seguir una tarea cortada sin empezar de cero.

Antes, «Continuar» (corte por pasos, tokens o tiempo) y «Reanudar» (cierre inesperado) mandaban al modelo un resumen de una línea: tenía que
volver a leer los mismos archivos y a sacar las mismas conclusiones. Aquí se guarda lo que el bucle añadió a la conversación en cada
paso (respuestas, llamadas y resultados) y, al seguir, se vuelve a poner tal cual detrás de la petición original. El principio de la
conversación queda idéntico, así que el motor puede reutilizar su caché.

Qué se guarda y qué no:
  · Un archivo por ejecución en `<datos>/turn_log/`, con los secretos ocultados y sin imágenes. Nunca en incógnito, sin conversación
    propia o con las transcripciones desactivadas (local_data.json). Apagar: ANDROMEDA_TURN_LOG=0.
  · Se borra al terminar la tarea, al borrar la conversación, a los 7 días o si la carpeta pasa de 100 MB.
Reglas al seguir: solo si la petición coincide con la guardada y el mensaje nuevo es EXACTAMENTE el que ofreció Andromeda. No se ejecuta
nada. Si el trabajo guardado llevaba contenido externo o privado, el turno nuevo empieza con las mismas restricciones. Ante cualquier duda se
sigue como antes, con el resumen.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from collections.abc import Awaitable
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger("andromeda.turn_log")

DIR = "turn_log"
RETENTION_DAYS = 7
MAX_DIR_BYTES = 100 * 1024 * 1024
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TOOLS = 200
_PATH_KEYS = ("path", "src", "dst", "file_path", "url", "query", "pattern", "name", "command")
_SAFE = re.compile(r"[^A-Za-z0-9_-]")
CHANGED = ("Desde que se guardó este trabajo han cambiado estos archivos: {files}. Lo que leíste de ellos ya no vale: vuelve a leerlos antes "
           "de usarlos o editarlos.")


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_TURN_LOG", "").strip().lower() not in ("0", "false", "no", "off")


def _key(conv: str) -> str:
    return hashlib.sha256(conv.encode("utf-8")).hexdigest()[:24]


def files_of(data_dir: Path, conv: str) -> list[Path]:
    return sorted((Path(data_dir) / DIR).glob(f"{_key(conv)}.*.jsonl"))


def purge(data_dir: Path, conv: str | None = None) -> int:
    """Borra lo guardado de una conversación (o de todas)."""
    found = files_of(data_dir, conv) if conv else list((Path(data_dir) / DIR).glob("*.jsonl*"))
    for f in found:
        f.unlink(missing_ok=True)
    return len(found)


def _retention(d: Path) -> None:
    rows = []
    for f in d.glob("*.jsonl*"):
        try:
            rows.append((f.stat().st_mtime, f.stat().st_size, f))
        except OSError:
            continue
    total = sum(r[1] for r in rows)
    for mtime, size, f in sorted(rows, key=lambda r: r[0]):
        if time.time() - mtime > RETENTION_DAYS * 86400 or total > MAX_DIR_BYTES:
            f.unlink(missing_ok=True)
            total -= size


def _clean(value):
    """Copia sin secretos. Las imágenes no se guardan."""
    from app.security.redact import redact_secrets
    if isinstance(value, str):
        return redact_secrets(value)[0]
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items() if k != "images"}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value if value is None or isinstance(value, (bool, int, float)) else str(value)


def _text(m: dict) -> str:
    return m["content"] if isinstance(m.get("content"), str) else ""


def _same_request(saved: str, raw: str) -> bool:
    """La interfaz recorta los mensajes antiguos a 2.000 caracteres o más y quita los adjuntos del texto."""
    raw = _clean(raw)
    return bool(raw) and (saved == raw or (len(raw) >= 1900 and saved.startswith(raw)) or saved.endswith("\n\n---\n\n" + raw))


def _read(f: Path) -> tuple[dict, list[dict]] | None:
    state: dict = {}
    messages: list[dict] = []
    try:
        with open(f, encoding="utf-8") as h:
            for line in h:
                try:
                    row = json.loads(line)
                except ValueError:                     # línea a medias: el proceso murió mientras escribía ese paso
                    del messages[state.get("n", 0):]
                    continue
                if "m" in row:
                    messages.append(row["m"])
                elif "s" in row:
                    state.update(row["s"])
                    state["n"] = len(messages)
    except (OSError, UnicodeDecodeError):
        return None
    messages = messages[:state.get("n", 0)]            # solo pasos completos: el estado se escribe al final de cada uno
    ok = messages and all(isinstance(m, dict) and isinstance(m.get("role"), str) for m in messages)
    return (state, messages) if ok and isinstance(state.get("text"), str) else None


def offer(data_dir: Path, conv: str, run_id: str, prompt: str) -> bool:
    """Anota el mensaje con el que se seguirá una ejecución interrumpida."""
    for f in files_of(data_dir, conv):
        if f.name == _name(conv, run_id) and _read(f) is not None:
            with open(f, "a", encoding="utf-8") as h:
                h.write("\n" + json.dumps({"s": {"prompt": _clean(prompt)}}, ensure_ascii=False) + "\n")
            return True
    return False


def _name(conv: str, run_id: str) -> str:
    return f"{_key(conv)}.{_SAFE.sub('_', run_id)[:64]}.jsonl"


@dataclass
class Restored:
    messages: list[dict]                     # conversación completa del turno, con el trabajo anterior en su sitio
    start: int                               # dónde empieza el trabajo guardado
    covers: int                              # mensajes de la interfaz que sustituye
    state: dict
    file: Path


def _last_user(messages: list[dict], before: int | None = None) -> int | None:
    return next((i for i in range((len(messages) if before is None else before) - 1, -1, -1) if messages[i].get("role") == "user"), None)


def restore(data_dir: Path, conv: str, raw: list[dict], messages: list[dict], *, resume_id: str | None = None) -> Restored | None:
    """`raw`: mensajes tal como llegaron. `messages`: los mismos con las capas de este turno. None = no hay nada que recuperar."""
    last = _last_user(raw)
    if last is None:
        return None
    j = last if resume_id else _last_user(raw, last)
    if j is None:
        return None
    for f in sorted(files_of(data_dir, conv), key=lambda p: p.stat().st_mtime, reverse=True):
        if resume_id and f.name != _name(conv, resume_id):
            continue
        got = _read(f)
        if got is None:
            continue
        state, saved = got
        if not _same_request(state["text"], _text(raw[j])) or not (resume_id or state.get("prompt") == _clean(_text(raw[last]))):
            continue
        at = _last_user(messages)
        if at is not None and not resume_id:
            at = _last_user(messages, at)
        if at is None:
            return None
        covers = j + 1 if state.get("whole") else min(int(state.get("covers") or 1), j + 1)
        start = j + 1 - covers
        if messages[:start] != raw[:start]:                   # algo cambió la conversación anterior: no se adivina
            return None
        return Restored([*messages[:start], *saved, *messages[at + 1:]], start, covers, state, f)
    return None


def _changed_files(state: dict, root, since: float) -> list[str]:
    out: list[str] = []
    for t in state.get("tools") or []:
        for k in ("path", "file_path", "dst"):
            p = (t.get("args") or {}).get(k)
            try:
                if p and root and str(p) not in out and (Path(root) / str(p)).is_file() and (Path(root) / str(p)).stat().st_mtime > since:
                    out.append(str(p))
            except (OSError, ValueError):
                continue
    return out[:20]


def _same_limits(state: dict, saved: list[dict], extra: dict, engine) -> None:
    """El contenido recuperado conserva sus restricciones: lo que era externo o privado lo sigue siendo."""
    outputs = [_text(m) for m in saved if m.get("role") in ("tool", "user")]
    if state.get("tainted"):
        extra["tainted"] = True
        extra["taint_reason"] = str(state.get("taint_reason") or "contenido externo")
        extra.setdefault("taint_kinds", set()).update(str(k) for k in state.get("taint_kinds") or [])
        if engine is not None:
            engine.taint(extra["taint_reason"])
            for t in outputs:
                engine.note_external(t)
    if state.get("private") and engine is not None:
        engine.private_read = True
        if hasattr(engine, "note_private"):
            for t in outputs:
                engine.note_private(t)


@dataclass
class TurnLog:
    file: Path
    run_id: str
    text: str
    covers: int
    layers: list[dict]
    anchor: dict
    first: list                                       # capas que solo valían para la petición original: [posición, texto]
    previous: dict = field(default_factory=dict)      # estado recuperado
    replaces: Path | None = None                      # registro de la ejecución que se está siguiendo
    _sent: list[dict] = field(default_factory=list)
    _bytes: int = 0
    _off: bool = False

    def _segment(self, messages: list[dict]) -> tuple[list[dict], bool]:
        i = next((n for n, m in enumerate(messages) if m is self.anchor), None)
        if i is not None:
            return messages[i:], False
        fixed = {id(m) for m in self.layers}          # la compactación absorbió el principio: se guarda la conversación entera
        i = next((n for n, m in enumerate(messages) if id(m) not in fixed), len(messages))
        return messages[i:], True

    def known_tools(self, events: list[dict]) -> list[dict]:
        """Acciones que constan: las recuperadas y las de esta ejecución."""
        return [*(self.previous.get("tools") or []), *events]

    def _state(self, loop, whole: bool) -> dict:
        extra, engine = loop.ctx.extra, loop.engine
        tools = [{"type": "tool", "name": e.get("name"), "ok": True,
                  "args": {k: str(e["args"][k])[:300] for k in _PATH_KEYS if e["args"].get(k)} if isinstance(e.get("args"), dict) else {}}
                 for e in loop.events if e.get("type") == "tool" and e.get("ok") and not e.get("cached")]
        return _clean({"run": self.run_id, "text": self.text, "covers": self.covers, "first": self.first, "whole": whole or bool(self.previous.get("whole")), "mode": loop.tool_mode,
                       "edited": bool(loop._edited), "touched": list(loop.touched)[-MAX_TOOLS:], "tools": self.known_tools(tools)[-MAX_TOOLS:],
                       "tainted": bool(extra.get("tainted") or getattr(engine, "tainted", False)),
                       "taint_reason": str(extra.get("taint_reason") or getattr(engine, "taint_reason", "")),
                       "taint_kinds": sorted(str(k) for k in extra.get("taint_kinds") or ()),
                       "private": bool(getattr(engine, "private_read", False))})

    def save(self, loop, messages: list[dict]) -> None:
        """Escribe lo nuevo del paso. Si la limpieza de contexto cambió lo anterior, se reescribe entero. Nunca lanza."""
        if self._off:
            return
        try:
            seg, whole = self._segment(messages)
            n = len(self._sent)
            fresh = not n or len(seg) < n or any(a is not b for a, b in zip(self._sent, seg, strict=False))
            rows = [json.dumps({"m": _clean(m)}, ensure_ascii=False) for m in (seg if fresh else seg[n:])]
            data = ("\n".join([*rows, json.dumps({"s": self._state(loop, whole)}, ensure_ascii=False)]) + "\n").encode("utf-8")
            if len(data) + (0 if fresh else self._bytes) > MAX_FILE_BYTES:
                self.drop()
                self._off = True
                return
            if fresh:
                tmp = self.file.with_suffix(".jsonl.tmp")
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as h:
                    h.write(data)
                os.replace(tmp, self.file)
                self._bytes = 0
            else:
                with open(self.file, "ab") as h:
                    h.write(data)
            self._bytes += len(data)
            self._sent = list(seg)
            if self.replaces is not None:                      # el nuevo ya lo contiene
                if self.replaces != self.file:
                    self.replaces.unlink(missing_ok=True)
                self.replaces = None
        except Exception:                                      # noqa: BLE001 — guardar es una ayuda: su fallo no detiene la tarea
            logger.warning("no se pudo guardar el trabajo del paso", exc_info=True)
            self.drop()
            self._off = True

    def begin(self, loop, messages: list[dict]) -> None:
        loop._edited = loop._edited or bool(self.previous.get("edited"))        # lo editado antes también se comprueba al cerrar
        loop.mutated = loop.mutated or loop._edited
        loop.touched += [str(p) for p in self.previous.get("touched") or [] if p not in loop.touched]
        self.save(loop, messages)

    def drop(self) -> None:
        try:
            self.file.unlink(missing_ok=True)
        except OSError:
            logger.debug("no se pudo borrar %s", self.file.name, exc_info=True)
        self._sent, self._bytes = [], 0

    def finish(self, events: list[dict]) -> None:
        """Tarea terminada: se borra. Si paró por un límite y se ofreció continuar, se queda con el mensaje que la retoma."""
        stop = next((e for e in reversed(events) if e.get("type") == "stopped"), None)
        prompt = ((stop or {}).get("resume") or {}).get("prompt")
        if not prompt or self._off or not self._sent:
            self.drop()
            return
        try:
            with open(self.file, "a", encoding="utf-8") as h:
                h.write(json.dumps({"s": {"prompt": _clean(prompt)}}, ensure_ascii=False) + "\n")
        except OSError:
            self.drop()


def of(loop) -> TurnLog | None:
    """Registro de ESTE bucle. Los agentes que lanza comparten contexto, pero no escriben en él."""
    extra = getattr(getattr(loop, "ctx", None), "extra", None)
    log = extra.get("turn_log") if isinstance(extra, dict) else None
    return log if log is not None and log.run_id == loop.run_id else None


def known_tools(loop) -> list[dict]:
    log = of(loop)
    return log.known_tools(loop.events) if log is not None else loop.events


async def save(loop, messages: list[dict]) -> None:
    if log := of(loop):
        await asyncio.to_thread(log.save, loop, messages)
        if (journal := loop.ctx.extra.get("effect_journal")) is not None and not log._off:
            await asyncio.to_thread(journal.seen)             # el resultado de esas acciones ya está en lo guardado

async def saving(loop, messages: list[dict], work: Awaitable):
    """Espera a la ejecución. Terminada, cancelada o fallida, se borra lo guardado; cortada por un límite, se queda para continuar."""
    if (log := of(loop)) is None:
        return await work
    result = None
    try:
        await asyncio.to_thread(log.begin, loop, messages)
        result = await work
        return result
    finally:
        log.finish(loop.events if result is not None and not result.cancelled else [])


def _original_layers(state: dict, layers: list[dict], turn_layers: list[dict]) -> list[dict]:
    """Repone las indicaciones de la petición original (tipo de tarea, guía de calidad…) donde estaban y quita las de «Continúa…»: siguen
    siendo las que valen, y con el mismo principio el motor no vuelve a leer la conversación entera."""
    ids = {id(m) for m in turn_layers}
    out = [m for m in layers if id(m) not in ids]
    for at, text in state.get("first") or []:
        out.insert(min(int(at), len(out)), {"role": "system", "content": str(text)})
    return out


def open_turn(data_dir: Path, conv: str, run_id: str, raw: list[dict], layers: list[dict], messages: list[dict], *, extra: dict, engine=None,
              turn_layers: list[dict] | None = None, root=None, resume_id: str | None = None, private: bool = False) -> list[dict]:
    """Mensajes con los que arranca el turno. Deja el registro en `extra["turn_log"]` si se puede guardar.
    `private`: no se escribe ni se lee nada (incógnito o transcripciones desactivadas)."""
    turn_layers = turn_layers or []
    if private or not enabled() or not conv or conv == "agent":
        return [*layers, *messages]
    try:
        old = restore(data_dir, conv, raw, messages, resume_id=resume_id)
        last = _last_user(raw)
        if last is None:
            return [*layers, *messages]
        covers, start, state = 1, 0, {}
        ids = {id(m) for m in turn_layers}
        first = [[i, _clean(_text(m))] for i, m in enumerate(layers) if id(m) in ids]
        if old is not None:
            state, start, messages = old.state, old.start, old.messages
            covers = old.covers + (0 if resume_id else last - _last_user(raw, last))
            _same_limits(state, messages[start:], extra, engine)
            if state.get("run"):
                extra["effects_from"] = state["run"]            # el diario de acciones sigue la misma ejecución (agent/effect_journal.py)
            messages = [m for m in messages if id(m) not in ids]
            if not resume_id:
                layers, first = _original_layers(state, layers, turn_layers), state.get("first") or []
            if changed := _changed_files(state, root, old.file.stat().st_mtime):
                at = _last_user(messages)
                messages = [*messages[:at], {"role": "system", "content": CHANGED.format(files=", ".join(changed))}, *messages[at:]]
            if extra.get("orchestrator") is not None:           # ya hay trabajo hecho: lo termina el chat principal
                extra["orchestrator"].enabled = False
        else:
            while start < last and start < len(messages) and messages[start] == raw[start]:
                start += 1
        d = Path(data_dir) / DIR
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        _retention(d)
        extra["turn_log"] = TurnLog(d / _name(conv, run_id), run_id, _clean(_text(raw[last])), covers, list(layers), messages[start], first, state,
                                    replaces=old.file if old is not None else None)
    except Exception:                                          # noqa: BLE001 — sin registro la tarea funciona como antes
        logger.warning("no se pudo preparar el registro del turno", exc_info=True)
        extra.pop("turn_log", None)
    return [*layers, *messages]
