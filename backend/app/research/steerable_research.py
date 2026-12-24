"""steerable_research.py — una investigación que se puede redirigir mientras corre, y un informe en el que cada afirmación lleva a su pasaje.

Bucle Planner → Executor → Synthesizer sobre una cola de búsquedas. Entre paso y paso se atiende lo que haya dicho la persona: una indicación
(se rehace la cola, sin tirar lo leído), un archivo (pasa a ser fuente), una lista de dominios de confianza (se busca y se cita solo ahí) o
«escribe ya con lo que tengas». Si llega mientras se planifica o se redacta, esa llamada se corta y se vuelve atrás; lo ya leído no se repite.

Quién decide qué se afirma es el código, no el modelo. De cada página se guardan sus pasajes numerados; un hallazgo solo entra si el pasaje que
cita existe y contiene sus cifras; una frase del informe solo sale si `environments/source_ground` le encuentra pasaje. Que una frase sin cifras
diga exactamente lo mismo que su pasaje no se puede comprobar sin leerla: por eso la cita enseña el pasaje. Páginas y archivos son DATOS."""
from __future__ import annotations

import asyncio
import re
import time
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from urllib.parse import quote, urlsplit

from app.environments import source_ground as G
from app.environments.file_slicer import Slice, score, words
from app.security.external_content import wrap_external

PASSAGE, MAX_PAGE, PER_TASK = 700, 24_000, 3
MIN_SAID = 0.5                                                # palabras de una frase que tienen que estar en lo que cita
MAX_HOSTS, MAX_TASKS, MAX_FINDINGS, MAX_FILE_PASSAGES = 12, 40, 120, 400
LANGS = {"es": "español", "en": "inglés", "ca": "catalán", "de": "alemán", "fr": "francés", "zh": "chino"}


@dataclass
class Budget:
    """Tope de UNA tanda: seguir una investigación acabada da otra."""
    max_queries: int = 14
    max_pages: int = 24
    max_seconds: float = 1200.0


@dataclass
class State:
    question: str
    lang: str = "es"
    kind: str = "steerable"
    phase: str = "plan"                                       # plan | search | write | done
    status: str = "running"                                   # running | done | budget | cancelled | failed
    tasks: list[dict] = field(default_factory=list)           # {id, q, status: pending|running|done|dropped, by: plan|steer|gap, hosts, sources}
    sources: list[dict] = field(default_factory=list)         # {id, kind: web|file, title, url, host, passages: [{n, ref, text}]}
    findings: list[dict] = field(default_factory=list)        # {id, task, source, n, text, quote}
    steers: list[dict] = field(default_factory=list)          # {id, kind: ask|hosts|files|write, text, status: queued|applied}
    hosts: list[str] = field(default_factory=list)            # dominios de confianza; vacío = todos
    seen: list[str] = field(default_factory=list)             # URL ya abiertas (también las que fallaron)
    failures: list[str] = field(default_factory=list)
    gaps_done: bool = False
    dropped: int = 0                                          # afirmaciones del modelo que se han quitado por no tener pasaje
    report: dict | None = None                                # {title, sections: [{title, paragraphs: [[{text, cites: [ref]}]]}], chart}
    model: str = ""
    elapsed: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> State:
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class Cancelled(Exception):
    pass


class Steered(Exception):
    """Ha llegado una indicación mientras se hacía algo que ya no vale."""


Ask = Callable[[str, str, dict, int], Awaitable[dict]]       # (papel, petición, esquema, tokens) → JSON; ValueError si no hay forma
Search = Callable[[str], Awaitable[list[dict]]]
Fetch = Callable[[str], Awaitable[dict]]

_S = {"type": "string"}
_STRS = {"type": "array", "items": _S}


def _obj(**props) -> dict:
    return {"type": "object", "properties": props, "required": list(props)}


def _list(item: dict) -> dict:
    return {"type": "array", "items": item}


def _line(v, n: int) -> str:
    return " ".join(str(v or "").split())[:n].strip()


def _strs(v, n: int, limit: int) -> list[str]:
    return list(dict.fromkeys(x for x in (_line(i, n) for i in v if isinstance(i, str)) if x))[:limit] if isinstance(v, list) else []


def _dicts(v) -> list[dict]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


# ── dominios ──
def clean_host(v: str) -> str:
    """«https://www.Ine.es/datos» → «ine.es». Vacío si no es un dominio."""
    t = str(v or "").strip().lower()
    h = urlsplit(t if "//" in t else f"//{t}").hostname or ""
    try:
        h = h.removeprefix("*.").removeprefix("www.").strip(".").encode("idna").decode("ascii")
    except UnicodeError:
        return ""
    return h if re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]", h) else ""


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def in_hosts(url: str, hosts: list[str]) -> bool:
    h = host_of(url)
    return not hosts or any(h == x or h.endswith("." + x) for x in hosts)


# ── pasajes ──
def passages(text: str) -> list[str]:
    """La página en trozos de unas pocas frases: lo que se enseña al pulsar una cita tiene que caber en una mirada."""
    out: list[str] = []
    act = ""
    for f in G.sentences(re.sub(r"[ \t\u00a0]+", " ", text or "")[:MAX_PAGE]):
        for t in (f.strip()[i:i + PASSAGE] for i in range(0, max(1, len(f.strip())), PASSAGE)):
            if act and len(act) + len(t) > PASSAGE:
                out.append(act)
                act = ""
            act = f"{act} {t}".strip()
    return [*out, act] if act else out


def _plain(t: str) -> str:
    return " ".join("".join(c for c in unicodedata.normalize("NFKC", t).casefold() if c.isalnum() or c.isspace()).split())


def literal(cita: str, pasaje: str, claim: str) -> str:
    """La frase del pasaje que respalda el hallazgo: la que copió el modelo si es literal; si no, la que más comparte con él."""
    c = _line(cita, 400).strip("«»\"“”'… ")
    if len(c) >= 12 and _plain(c) in _plain(pasaje):
        return c
    ws, nums = set(words(claim)), {v for _, vs, _ in G.numbers(claim) for v in vs}
    peso = lambda f: (len(nums & {v for _, vs, _ in G.numbers(f) for v in vs}) * 3 + len(ws & set(words(f))))      # noqa: E731
    mejor = max(G.sentences(pasaje), key=peso, default="")
    return _line(mejor, 400) if mejor and peso(mejor) >= 2 else ""


def link(source: dict, cita: str = "") -> str:
    """La dirección de la fuente, que además lleva al sitio exacto: el navegador busca la frase y la resalta (fragmento `:~:text=`)."""
    u = source.get("url") or ""
    if not u or not cita or u.lower().split("?")[0].endswith(".pdf"):
        return u
    ws = cita.split()
    e = lambda x: quote(" ".join(x), safe="").replace("-", "%2D")                                                 # noqa: E731
    return u.split("#")[0] + "#:~:text=" + (e(ws) if len(ws) <= 8 else f"{e(ws[:4])},{e(ws[-4:])}")


_FCITE = re.compile(r"\s?[\[(]\s*(?:F\s?\d{1,3}\s*[,;y ]*)+[\])]", re.I)
_FBARE = re.compile(r"\[[^\]\n]*\]|,?\s*(?:\b(?:según|segons|como|com|as|per|wie|laut|selon|comme|menciona\w*|indica\w*|muestra\w*|señala\w*|shown|stated|en|in|el|la|los|the|hallazgos?|findings?)\s+){0,4}\bF(\d{1,3})\b", re.I)
_AUNQUE = re.compile(r"\s*(?:aunque|si bien|mientras(?: que)?|a pesar de que|encara que|tot i que|mentre que|although|though|while|whereas|obwohl|während|bien que|alors que|虽然|尽管)\s*", re.I)
_MDLINK = re.compile(r"!?\[([^\]\n]{0,300})\]\([^)\s]{1,2000}\)")
_URL = re.compile(r"\(?https?://\S+")


class SteerableResearch:
    def __init__(self, state: State, *, ask: Ask, search: Search, fetch: Fetch, budget: Budget | None = None, limit: int = 12_000,
                 save: Callable[[dict], None] | None = None, changed: Callable[[], None] | None = None, clock: Callable[[], float] = time.monotonic):
        self.st, self.ask, self.search, self.fetch = state, ask, search, fetch
        self.budget, self.limit = budget or Budget(), max(4000, limit)
        self._save, self._changed, self._clock = save, changed, clock
        self._t0, self._queries, self._pages = clock() - state.elapsed, 0, 0
        self._start = clock()
        self._cancel, self._steer = asyncio.Event(), asyncio.Event()
        self._files: dict[int, list[Slice]] = {}

    # ── mandos ─────────────────────────────────────────────────────────────
    def plan(self, qs: list[str]) -> None:
        """Un plan escrito por la persona: no se le pide al modelo."""
        self._add(_strs(qs, 160, 8), "plan")

    def cancel(self) -> None:
        self._cancel.set()

    def steer(self, *, text: str = "", hosts: list[str] | None = None, files: list[Slice] | None = None, write: bool = False) -> list[dict]:
        """Encola lo que dice la persona; se aplica en el siguiente hueco. → las órdenes encoladas. ValueError si no hay nada que hacer."""
        nuevas: list[dict] = []
        if hosts is not None:
            limpios = list(dict.fromkeys(h for h in map(clean_host, hosts) if h))[:MAX_HOSTS]
            if any(str(h).strip() for h in hosts) and not limpios:
                raise ValueError("no hay ningún dominio válido")
            if limpios != self.st.hosts:
                nuevas.append({"kind": "hosts", "text": ", ".join(limpios), "hosts": limpios})
        if files:
            nuevas.append({"kind": "files", "text": ", ".join(dict.fromkeys(s.file for s in files))})
        if _line(text, 1200):
            nuevas.append({"kind": "ask", "text": _line(text, 1200)})
        if write:
            nuevas.append({"kind": "write", "text": ""})
        if not nuevas:
            raise ValueError("no hay nada que cambiar")
        for s in nuevas:
            s |= {"id": len(self.st.steers) + 1, "status": "queued"}
            self.st.steers.append(s)
            if s["kind"] == "files":
                self._files[s["id"]] = files or []
        self._steer.set()
        self._touch()
        return nuevas

    def _touch(self, save: bool = False) -> None:
        self.st.elapsed = self._clock() - self._t0
        if save and self._save:
            self._save(self.st.to_dict())
        if self._changed:
            self._changed()

    async def _wait(self, coro, *, breakable: bool = False):
        """Espera sin dejar de atender: parar corta cualquier cosa; una indicación corta solo lo que ella misma deja sin sentido."""
        t = asyncio.ensure_future(coro)
        avisos = [asyncio.ensure_future(self._cancel.wait()), *([asyncio.ensure_future(self._steer.wait())] if breakable else [])]
        try:
            await asyncio.wait({t, *avisos}, return_when=asyncio.FIRST_COMPLETED)
            if self._cancel.is_set():
                raise Cancelled
            if breakable and self._steer.is_set():
                raise Steered
            return await t
        finally:
            for x in (t, *avisos):
                if not x.done():
                    x.cancel()
            await asyncio.gather(t, *avisos, return_exceptions=True)

    def _spent(self) -> str:
        if self._queries >= self.budget.max_queries:
            return f"{self._queries} búsquedas"
        if self._pages >= self.budget.max_pages:
            return f"{self._pages} páginas"
        return "tiempo" if self._clock() - self._start >= self.budget.max_seconds else ""

    # ── bucle ──────────────────────────────────────────────────────────────
    async def run(self) -> State:
        st, st.status = self.st, "running"
        for t in st.tasks:
            if t["status"] == "running":                                   # se cortó a medias en otra sesión
                t["status"] = "pending"
        self._touch(True)
        ya = False
        while True:
            try:
                ya = await self._apply() or ya
                if not st.tasks and not ya:
                    await self._plan()
                if not ya and (t := next((t for t in st.tasks if t["status"] == "pending"), None)):
                    if gasto := self._spent():
                        st.failures.append(f"Tope alcanzado ({gasto}): quedan {sum(t['status'] == 'pending' for t in st.tasks)} búsquedas sin hacer")
                        ya = True
                    else:
                        st.phase = "search"
                        await self._do(t)
                    continue
                if not ya and not st.gaps_done and st.findings:
                    await self._gaps()
                    continue
                st.phase = "write"
                self._touch(True)
                st.report = await self._write()
                if self._steer.is_set():                                   # llegó justo al terminar: se atiende antes de darla por acabada
                    ya = False
                    continue
                st.phase, st.status = "done", "budget" if any(t["status"] == "pending" for t in st.tasks) else "done"
            except Steered:
                ya = False
                continue
            except Cancelled:
                st.status = "cancelled"
            except Exception as exc:                                       # noqa: BLE001 — el motivo se enseña; lo leído queda guardado
                st.status = "failed"
                st.failures.append(f"Se paró: {_line(exc, 200) or type(exc).__name__}")
            for t in st.tasks:
                if t["status"] == "running":
                    t["status"] = "pending"
            self._touch(True)
            return st

    # ── Planner ────────────────────────────────────────────────────────────
    def _brief(self) -> str:
        dicho = [s["text"] for s in self.st.steers if s["kind"] == "ask" and s["status"] == "applied"]
        return f"PREGUNTA: {self.st.question}" + ("\nINDICACIONES DE LA PERSONA, por orden (la última manda):\n" + "\n".join(f"- {x}" for x in dicho[-8:]) if dicho else "")

    def _known(self, n: int) -> str:
        out, libre = [], n
        for f in self._live():
            if libre < len(f["text"]):
                break
            out.append(f"- {f['text']}")
            libre -= len(f["text"]) + 3
        return "\n".join(out)

    def _add(self, qs: list[str], by: str) -> int:
        ya = {_plain(t["q"]) for t in self.st.tasks if t["status"] != "dropped"}
        n = 0
        for q in qs:
            if _plain(q) and _plain(q) not in ya and len(self.st.tasks) < MAX_TASKS:
                self.st.tasks.append({"id": len(self.st.tasks) + 1, "q": q, "status": "pending", "by": by, "hosts": [], "sources": []})
                ya.add(_plain(q))
                n += 1
        return n

    async def _plan(self) -> None:
        self.st.phase = "plan"
        self._touch()
        try:
            d = await self._wait(self.ask("plan", f"{self._brief()}\n\nEscribe entre 3 y 6 búsquedas web distintas que, juntas, permitan responder a fondo: datos, contexto, comparación, y la postura contraria si la hay. "
                                          "Cada una con las palabras que pondrías en un buscador, sin comillas ni operadores.", _obj(queries=_STRS), 500), breakable=True)
            qs = _strs(d.get("queries"), 160, 6)
        except ValueError:
            qs = []
        self._add(qs or [_line(self.st.question, 160)], "plan")
        self._touch(True)

    async def _apply(self) -> bool:
        """Atiende lo que haya en la cola. → True si la persona quiere el informe ya."""
        st, ya = self.st, False
        while cola := [s for s in st.steers if s["status"] == "queued"]:
            self._steer.clear()
            for s in cola:
                if s["kind"] == "hosts":
                    st.hosts = s.get("hosts") or []
                    for t in st.tasks:                                    # lo que se buscó fuera de esos dominios se vuelve a buscar dentro
                        if t["status"] == "done" and t["hosts"] != st.hosts and st.hosts and not any(self._ok(x) for x in st.sources if x["id"] in t["sources"]):
                            t["status"] = "pending"
                    ya = False
                elif s["kind"] == "files":
                    await self._take(self._files.pop(s["id"], []))
                    ya = False
                elif s["kind"] == "write":
                    ya = True
                s["status"] = "applied"
            if any(s["kind"] in ("ask", "files") for s in cola):
                st.gaps_done = False
            if self._spent() and any(s["kind"] != "write" for s in cola):       # lo pide la persona: tiene su propia tanda
                self._queries, self._pages, self._start = 0, 0, self._clock()
            if pedidas := [s["text"] for s in cola if s["kind"] == "ask"]:
                ya = ya and cola[-1]["kind"] == "write"
                if st.tasks and not ya:
                    await self._replan(pedidas)
            self._touch(True)
        return ya

    async def _replan(self, pedidas: list[str]) -> None:
        st = self.st
        st.phase = "plan"
        self._touch()
        pend = [t for t in st.tasks if t["status"] == "pending"]
        try:
            d = await self._wait(self.ask("replan", f"{self._brief()}\n\nLa investigación está en marcha y la persona acaba de decir: " + " / ".join(f"«{p}»" for p in pedidas)
                                          + "\n\nBÚSQUEDAS HECHAS:\n" + ("\n".join(f"- {t['q']}" for t in st.tasks if t["status"] == "done") or "- ninguna")
                                          + "\n\nBÚSQUEDAS PENDIENTES:\n" + ("\n".join(f"{t['id']}. {t['q']}" for t in pend) or "- ninguna")
                                          + "\n\nYA SE SABE:\n" + (self._known(2500) or "- nada")
                                          + "\n\n`keep`: los números de las pendientes que siguen sirviendo. `queries`: de 1 a 3 búsquedas nuevas que respondan a lo que acaba de decir.",
                                          _obj(keep=_list({"type": "integer"}), queries=_STRS), 500))
            keep = {k for k in d.get("keep") or [] if isinstance(k, int)} if isinstance(d.get("keep"), list) else {t["id"] for t in pend}
            qs = _strs(d.get("queries"), 160, 4)
        except ValueError:                                                # sin modelo que replanifique se busca lo dicho tal cual, y no se tira nada
            keep, qs = {t["id"] for t in pend}, []
        for t in pend:
            if t["id"] not in keep:
                t["status"] = "dropped"
        if not self._add(qs, "steer") and not any(t["status"] == "pending" for t in st.tasks):
            self._add([_line(p, 160) for p in pedidas], "steer")
        nuevas = [t for t in st.tasks if t["by"] == "steer" and t["status"] == "pending"]
        st.tasks = [t for t in st.tasks if t not in nuevas and t["status"] != "pending"] + nuevas + [t for t in st.tasks if t["status"] == "pending" and t not in nuevas]

    async def _gaps(self) -> None:
        self.st.gaps_done = True
        self.st.phase = "plan"
        self._touch()
        if self._spent():
            return
        try:
            d = await self._wait(self.ask("gaps", f"{self._brief()}\n\nYA SE SABE:\n{self._known(self.limit // 2)}\n\n¿Qué falta para responder bien? De 0 a 2 búsquedas nuevas; lista vacía si ya está.", _obj(queries=_STRS), 300), breakable=True)
        except ValueError:
            return
        self._add(_strs(d.get("queries"), 160, 2), "gap")

    # ── Executor ───────────────────────────────────────────────────────────
    def _ok(self, s: dict) -> bool:
        return s["kind"] == "file" or in_hosts(s["url"], self.st.hosts)

    def _live(self) -> list[dict]:
        """Los hallazgos que cuentan ahora: los de fuentes que siguen siendo de confianza."""
        ok = {s["id"] for s in self.st.sources if self._ok(s)}
        return [f for f in self.st.findings if f["source"] in ok]

    async def _hits(self, t: dict) -> list[dict]:
        hosts = self.st.hosts
        t["hosts"] = list(hosts)
        out: list[dict] = []
        for q in [f"{t['q']} site:{h}" for h in hosts[:3]] or [t["q"]]:
            self._queries += 1
            try:
                out += await self._wait(self.search(q))
            except (Cancelled, Steered):
                raise
            except Exception as exc:                                       # noqa: BLE001 — un buscador caído no tumba la investigación
                self.st.failures.append(f"No se pudo buscar «{q}» ({type(exc).__name__})")
        if len(hosts) > 3:
            self._queries += 1
            try:
                out += await self._wait(self.search(t["q"]))
            except (Cancelled, Steered):
                raise
            except Exception:                                              # noqa: BLE001 — ya hay resultados de los tres primeros
                pass
        vistos: dict[str, dict] = {}
        for r in out:
            u = str(r.get("url") or "")
            if u.startswith(("http://", "https://")) and in_hosts(u, hosts):   # el buscador no siempre respeta «site:»
                vistos.setdefault(u, r)
        if not vistos:
            self.st.failures.append(f"Sin resultados para «{t['q']}»" + (f" en {', '.join(hosts)}" if hosts else ""))
        return list(vistos.values())

    async def _do(self, t: dict) -> None:
        st = self.st
        t["status"] = "running"
        self._touch()
        previos = [s for s in st.sources if s["kind"] == "file" and s["id"] not in t["sources"]]
        nuevos = [r for r in await self._hits(t) if r["url"] not in st.seen][:max(0, min(PER_TASK, self.budget.max_pages - self._pages))]
        st.seen += [r["url"] for r in nuevos]
        self._pages += len(nuevos)
        for r, p in zip(nuevos, await self._wait(asyncio.gather(*(self.fetch(r["url"]) for r in nuevos), return_exceptions=True)), strict=True):
            trozos = [] if isinstance(p, BaseException) else passages(str(p.get("text") or ""))
            if not trozos:
                st.failures.append(f"No se pudo leer {host_of(r['url'])}: " + (_line(p, 90) or type(p).__name__ if isinstance(p, BaseException) else "página sin texto"))
                continue
            sid = len(st.sources) + 1
            st.sources.append({"id": sid, "kind": "web", "title": _line(p.get("title") or r.get("title"), 200) or host_of(r["url"]), "url": r["url"], "host": host_of(r["url"]),      # type: ignore[union-attr]
                               "passages": [{"n": i, "text": x} for i, x in enumerate(trozos, 1)]})
            t["sources"].append(sid)
        self._touch(True)
        for s in [x for x in st.sources if x["id"] in t["sources"]] + previos:
            if self._cancel.is_set():
                raise Cancelled
            if any(x["kind"] in ("hosts", "ask") and x["status"] == "queued" for x in st.steers) and s["kind"] == "web":
                break                                                      # la siguiente página puede no hacer falta: se decide con lo nuevo
            await self._read(t, s)
        else:
            t["status"] = "done"
            self._touch(True)
            return
        t["status"] = "done" if any(f["task"] == t["id"] for f in st.findings) else "pending"
        self._touch(True)

    async def _take(self, trozos: list[Slice]) -> None:
        """Los archivos de la persona son fuentes como las demás, con su página o su celda por dirección."""
        for archivo in dict.fromkeys(s.file for s in trozos):
            ps = [{"n": i, "ref": s.ref, "text": t} for i, (s, t) in enumerate(((s, t) for s in trozos if s.file == archivo for t in passages(s.text)), 1)][:MAX_FILE_PASSAGES]
            if ps:
                self.st.sources.append({"id": len(self.st.sources) + 1, "kind": "file", "title": archivo, "url": "", "host": "", "passages": ps})
                await self._read({"id": 0, "q": self.st.question, "sources": []}, self.st.sources[-1])

    def _slices(self, fuentes: list[dict]) -> list[Slice]:
        return [Slice(f"{s['id']} §{p['n']}", str(s["id"]), "", p["text"], n=p["n"]) for s in fuentes for p in s["passages"]]

    async def _read(self, t: dict, s: dict) -> None:
        """Una fuente, una pregunta: hallazgos con su pasaje y su cita literal. Lo que no está en el pasaje no entra."""
        st, trozos = self.st, self._slices([s])
        notas, libre, dentro = score(trozos, f"{t['q']} {st.question}"), self.limit, set()
        if s["kind"] == "file" and t["id"] and not any(notas):
            return                                                         # el archivo no habla de esta búsqueda
        for i in sorted(range(len(trozos)), key=lambda i: (-notas[i], i)):
            if len(trozos[i].text) + 12 <= libre:
                dentro.add(i)
                libre -= len(trozos[i].text) + 12
        cuerpo = "\n".join(f"[{trozos[i].n}] {trozos[i].text}" for i in sorted(dentro))
        try:
            d = await self._wait(self.ask("read", wrap_external(f"{s['title']}\n{cuerpo}", s["url"] or s["title"]) + f"\n\n{self._brief()}\nAHORA SE BUSCA: {t['q']}\n\n`source`: qué es la página de arriba (information, advertising u off_topic). Si es information, saca hasta 6 hallazgos que sirvan para responder a la pregunta: datos a favor, "
                                          f"en contra, precios, plazos, condiciones y excepciones. Cada uno: `text`, una frase completa en {LANGS.get(st.lang, 'español')} que se entienda sola (quién, qué, cuándo y la cifra con su unidad); `passage`, el número del pasaje; "
                                          "`quote`, las palabras exactas del pasaje, copiadas sin traducir. Si es publicidad o trata de otra cosa, lista vacía.",
                                          _obj(source={"type": "string", "enum": ["information", "advertising", "off_topic"]}, findings=_list(_obj(text=_S, passage={"type": "integer"}, quote=_S))), 1100))
        except ValueError:
            st.failures.append(f"El modelo no supo resumir {s['host'] or s['title']}")
            return
        if d.get("source") == "advertising" and s["kind"] == "web":
            st.failures.append(f"{s['host']} parece publicidad: no se usa")
            return
        por_n, ya = {p["n"]: p["text"] for p in s["passages"]}, {_plain(f["text"]) for f in st.findings}
        for x in _dicts(d.get("findings"))[:8]:
            frase, n = self._clean(x.get("text"), 420), x.get("passage")
            if len(words(frase)) < 3 and not G.numbers(frase) or _plain(frase) in ya or len(st.findings) >= MAX_FINDINGS:
                continue
            q = _line(x.get("quote"), 400)
            if n not in por_n or (len(_plain(q)) >= 12 and _plain(q) not in _plain(por_n[n])):          # se equivocó de número: manda la cita literal
                n = next((k for k, v in por_n.items() if len(_plain(q)) >= 12 and _plain(q) in _plain(v)), n)
            if n not in por_n:
                st.dropped += 1
                continue
            src = G.Sources([Slice(f"{s['id']} §{n}", str(s["id"]), "", por_n[n], n=n)], given=st.question)
            lit = literal(q, por_n[n], frase)
            comun = {w[:5] for w in words(frase)} & {w[:5] for w in words(por_n[n] + " " + s["title"])}
            if G.check(f"{frase} [{s['id']} §{n}]", src)[1] or not lit or not (comun or G.numbers(frase)):          # «no hay información en la fuente» no es un hallazgo
                st.dropped += 1
                continue
            st.findings.append({"id": len(st.findings) + 1, "task": t["id"], "source": s["id"], "n": n, "text": frase, "quote": lit})
            ya.add(_plain(frase))
        self._touch(True)

    @staticmethod
    def _clean(v, n: int) -> str:
        """Texto del modelo sin enlaces ni direcciones: las únicas que salen son las de las fuentes."""
        return _line(re.sub(r"\s+([.,;:])", r"\1", _URL.sub("", _MDLINK.sub(r"\1", str(v or "")))).replace("**", "").lstrip("#-•* "), n)

    # ── Synthesizer ────────────────────────────────────────────────────────
    async def _write(self) -> dict:
        st, vivos = self.st, self._live()
        if not vivos:
            return {"title": st.question, "sections": [], "chart": None}
        src = G.Sources(self._slices([s for s in st.sources if self._ok(s)]), given=st.question)
        usados, libre = [], self.limit
        for f in vivos:
            if (libre := libre - len(f["text"]) - 8) < 0:
                break
            usados.append(f)
        lista = "\n".join(f"F{f['id']}: {f['text']}" for f in usados)
        plan = await self._outline(usados, lista)
        por_id = {f["id"]: f for f in vivos}
        secciones: list[dict] = []
        for i, (titulo, ids) in enumerate(plan["sections"]):
            self._touch()
            suyos = [por_id[k] for k in ids]
            parrafos: list[list[dict]] = []
            try:
                d = await self._wait(self.ask("write", f"{self._brief()}\n\nEscribe en {LANGS.get(st.lang, 'español')} el apartado {i + 1} de {len(plan['sections'])}, «{titulo}», del informe «{plan['title']}». "
                                              "Dos o tres párrafos que expliquen y relacionen, no una lista. TODAS las frases afirman algo de estos hallazgos y acaban con los suyos entre corchetes, así: [F3] o [F3, F7]. "
                                              "Si dos se contradicen, dilo. Usa las palabras de los hallazgos: ni conclusiones tuyas («esto demuestra…», «lo que refleja…»), ni nada de fuera, ni relleno.\n\n" + "\n".join(f"F{f['id']}: {f['text']}" for f in suyos), _obj(paragraphs=_STRS), 1500), breakable=True)
                parrafos = [p for p in (self._cited(x, src, por_id) for x in _strs(d.get("paragraphs"), 3000, 6)) if p]
            except ValueError:
                pass
            puesto = {w for p in parrafos for f in p for w in [_plain(f["text"])]}
            if faltan := [f for f in suyos if not self._told(f, puesto)]:   # lo que el modelo no contó, o contó sin respaldo, sale con las palabras del hallazgo
                parrafos.append([{"text": f["text"].rstrip(".") + ".", "cites": [f"{f['source']} §{f['n']}"]} for f in faltan])
            secciones.append({"title": titulo, "paragraphs": parrafos})
        return {"title": plan["title"], "sections": secciones, "chart": await self._chart(usados)}

    @staticmethod
    def _told(f: dict, puesto: set[str]) -> bool:
        """¿Está ya ese hallazgo en el apartado? Sus cifras, o casi todas sus palabras si no lleva."""
        nums = re.findall(r"\d+", _plain(f["text"]))
        ws = {w[:5] for w in words(f["text"])}
        return any(all(re.search(rf"(?<!\d){n}(?!\d)", p) for n in nums) if nums else len(ws & {w[:5] for w in words(p)}) >= 0.7 * len(ws) for p in puesto)

    async def _outline(self, usados: list[dict], lista: str) -> dict:
        ids = {f["id"] for f in usados}
        try:
            d = await self._wait(self.ask("outline", f"{self._brief()}\n\nOrganiza en {LANGS.get(self.st.lang, 'español')} un informe que responda a la pregunta. `title`: el tema, sin punto final. `sections`: de 1 a {max(1, min(5, len(usados) // 3))}, con 2 o más hallazgos cada uno; "
                                          "el primero responde directamente. Cada uno con un `title` que diga algo y los números de los hallazgos (`findings`) que usa. Deja fuera los que no respondan a lo que se pide.\n\n" + lista,
                                          _obj(title=_S, sections=_list(_obj(title=_S, findings=_list({"type": "integer"})))), 700), breakable=True)
        except ValueError:
            d = {}
        secs = []
        for s in _dicts(d.get("sections"))[:6]:
            suyos = list(dict.fromkeys(k for k in s.get("findings") or [] if k in ids)) if isinstance(s.get("findings"), list) else []
            if suyos and (t := self._clean(s.get("title"), 120).rstrip(".")):
                secs.append((t, suyos[:14]))
        if not secs:                                                       # un apartado por búsqueda, que ya es un orden con sentido
            q = {t["id"]: t["q"] for t in self.st.tasks}
            for tid in dict.fromkeys(f["task"] for f in usados):
                secs.append((_line(q.get(tid) or self.st.question, 120), [f["id"] for f in usados if f["task"] == tid][:14]))
        while len(secs) > max(1, len(usados) // 3):                        # un apartado por hallazgo no es un informe: el más corto se une al de al lado
            i = min(range(len(secs)), key=lambda k: len(secs[k][1]))
            j = i - 1 if i else 1
            secs[j] = (secs[j][0], list(dict.fromkeys(secs[j][1] + secs[i][1])))
            secs.pop(i)
        return {"title": self._clean(d.get("title"), 160).rstrip(".") or _line(self.st.question, 160), "sections": secs[:6]}

    def _cited(self, parrafo: str, src: G.Sources, por_id: dict[int, dict]) -> list[dict]:
        """Las frases del párrafo que tienen pasaje, con su cita. Lo que cuelga detrás de la última cita («…, lo que demuestra que…») se corta si no lo dice nadie."""
        def cambia(m: re.Match) -> str:
            return "".join(f" [{f['source']} §{f['n']}]" for k in dict.fromkeys(map(int, re.findall(r"\d{1,3}", m.group(0)))) if (f := por_id.get(k)))
        dicho: dict[str, set[str]] = {}
        for f in por_id.values():                                          # en el idioma del informe, aunque la página esté en otro
            dicho.setdefault(f"{f['source']} §{f['n']}", set()).update(words(f["text"]))
        pasaje = {s.ref: s.text for s in src.slices}

        def suena(t: str, refs: list[str]) -> bool:
            """¿Habla de lo mismo que sus fuentes? No prueba que diga lo mismo, pero caza lo que solo lleva la cita de adorno."""
            ws = set(words(G.CITE.sub("", t)))
            bolsa = {w[:5] for r in refs for w in dicho.get(r, set()) | set(words(pasaje.get(r, "")))}
            return bool(ws) and sum(w[:5] in bolsa for w in ws) / len(ws) >= MIN_SAID
        def tramo(t: str) -> bool:
            """Un trozo de frase que acaba en su cita: sus cifras están en el pasaje y habla de lo mismo."""
            return not G.check(t, src)[1] and (not words(G.CITE.sub("", t)) or suena(t, G.refs_in(t)))
        limpio = _URL.sub("", _MDLINK.sub(r"\1", parrafo))
        limpio = re.sub(r"([.!?])(\s?\[\s*F\d[^\]]*\])", r"\2\1", _FBARE.sub(lambda m: f" [F{m.group(1)}]" if m.group(1) else m.group(0), limpio))
        out = []
        for frase in G.sentences(_FCITE.sub(cambia, limpio)):
            marcas, corte, ini = list(G.CITE.finditer(frase)), 0, 0
            for i, m in enumerate(marcas):                                 # «A [F1], lo que sugiere B [F2]»: si B no se sostiene, se queda A
                if i + 1 < len(marcas) and marcas[i + 1].start() == m.end():
                    continue
                if not tramo(frase[ini:m.end()]):
                    break
                corte = ini = m.end()
            else:
                cola = frase[ini:]
                if marcas and (len(words(cola)) < 3 or (not G.check(cola, src)[1] and suena(cola, G.refs_in(frase)))):
                    corte = len(frase)
            if marcas:
                self.st.dropped += corte < len(frase)
                if not corte:
                    continue
                if corte < len(frase) and (m := _AUNQUE.match(frase)):     # «Aunque A, B» sin la B no es una frase: queda «A»
                    frase, corte = frase[m.end():m.end() + 1].upper() + frase[m.end() + 1:], corte - m.end()
                frase = frase[:corte]
            citas, motivo = G.check(frase, src)
            t = re.sub(r"\s*\[[^\]]{0,60}\]", "", self._clean(G.CITE.sub("", frase), 900))
            t = re.sub(r"[,;:]\s*(?=[,;:.]|$)", "", t).strip()
            if motivo or not citas or (len(words(t)) < 3 and not G.numbers(t)) or not suena(t, citas):      # sin pasaje no hay frase, tampoco las de adorno
                self.st.dropped += bool(len(words(t)) >= 3)
                continue
            out.append({"text": t if t[-1] in ".!?。！？" else t + ".", "cites": citas[:4]})
        return out

    async def _chart(self, usados: list[dict]) -> dict | None:
        """Un gráfico si los hallazgos traen una serie comparable. Con un solo punto que no esté en su pasaje, no hay gráfico."""
        con = [f for f in usados if G.numbers(f["text"])]
        if len(con) < 2:
            return None
        try:
            d = await self._wait(self.ask("chart", f"{self._brief()}\n\n¿Hay entre estos hallazgos 3 o más cifras de lo mismo, en la misma unidad, que se entiendan mejor en un gráfico? Si no, `points` vacío. `kind`: line si es una evolución en el tiempo, bar si se "
                                          "comparan cosas. `value` es la cifra tal cual y `finding` el hallazgo del que sale.\n\n" + "\n".join(f"F{f['id']}: {f['text']}" for f in con),
                                          _obj(title=_S, unit=_S, kind={"type": "string", "enum": ["bar", "line"]}, points=_list(_obj(label=_S, value={"type": "number"}, finding={"type": "integer"}))), 600), breakable=True)
        except ValueError:
            return None
        por_id, puntos, refs = {f["id"]: f for f in con}, [], []
        for p in _dicts(d.get("points"))[:12]:
            f, v = por_id.get(p.get("finding")), p.get("value")               # type: ignore[arg-type]
            if f is None or isinstance(v, bool) or not isinstance(v, (int, float)) or not any(abs(x - v) < 1e-9 for _, vs, _ in G.numbers(f["text"]) for x in vs):
                return None
            puntos.append((_line(p.get("label"), 40), v))
            refs.append(f"{f['source']} §{f['n']}")
        if len(puntos) < 3 or len({a for a, _ in puntos}) < len(puntos) or not all(a for a, _ in puntos):
            return None
        u = _line(d.get("unit"), 20)
        return {"title": self._clean(d.get("title"), 120), "refs": list(dict.fromkeys(refs)),
                "chart": {"kind": "line" if d.get("kind") == "line" else "bar", "categories": [a for a, _ in puntos], "series": [{"name": u or self._clean(d.get("title"), 60), "values": [v for _, v in puntos]}]}}


# ── para enseñar ──
def cite_map(st: State) -> dict[str, dict]:
    """Cada cita del informe con lo que hay detrás: fuente, dirección exacta, cita literal y pasaje."""
    rep = st.report or {}
    refs = [r for s in rep.get("sections", []) for p in s["paragraphs"] for f in p for r in f["cites"]] + ((rep.get("chart") or {}).get("refs") or [])
    por, out = {s["id"]: s for s in st.sources}, {}
    for r in dict.fromkeys(refs):
        sid, _, n = r.partition(" §")
        s = por[int(sid)]
        p = next(x for x in s["passages"] if x["n"] == int(n))
        cita = next((f["quote"] for f in st.findings if f["source"] == s["id"] and f["n"] == p["n"]), "")
        out[r] = {"source": s["id"], "title": s["title"], "host": s["host"], "place": p.get("ref", ""), "url": link(s, cita or " ".join(p["text"].split()[:8])), "quote": cita, "passage": p["text"]}
    return out


def view(st: State) -> dict:
    """El estado sin los textos de las páginas: lo que necesita la pantalla en cada cambio."""
    n: dict[int, int] = {}
    for f in st.findings:
        n[f["source"]] = n.get(f["source"], 0) + 1
    d = {k: getattr(st, k) for k in ("question", "lang", "phase", "status", "hosts", "failures", "dropped", "report", "model")}
    return {**d, "elapsed": round(st.elapsed), "tasks": [{k: t[k] for k in ("id", "q", "status", "by")} for t in st.tasks], "steers": [{k: s[k] for k in ("id", "kind", "text", "status")} for s in st.steers],
            "sources": [{**{k: s[k] for k in ("id", "kind", "title", "url", "host")}, "findings": n.get(s["id"], 0), "used": s["kind"] == "file" or in_hosts(s["url"], st.hosts)} for s in st.sources],
            "findings": len(st.findings), "cites": cite_map(st)}
