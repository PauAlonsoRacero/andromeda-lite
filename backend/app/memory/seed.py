"""memory/seed.py — NEW-65: sembrar la memoria inicial desde material que la persona elige.

Flujo (todo en local, sin modelo y sin red):
  1. `extract(paths)`: lee carpetas/archivos elegidos (correo enviado .eml/.mbox, notas y documentos de texto) y saca
     PRECEDENTES: contactos habituales (cabeceras To/Cc, ≥ 2 mensajes), estilo de escritura (saludo y despedida más
     frecuentes, longitud media de frase), proyectos (títulos «Proyecto X», «Proyecto: X») y convenciones («siempre…»,
     «nunca…», «always…», «never…»). Cada propuesta lleva fuente, ámbito, fecha y `belief: inferred`.
  2. Nada se escribe al escanear: la siembra queda en `<datos>/memory_seed.json` como propuestas revisables.
  3. `accept`: solo las aceptadas entran, SIEMPRE como inferidas (nunca confirmadas), con `source=seed:<archivo>` (la
     respuesta puede citar su origen) y `source_ref=seed:<id>:<n>`. Lo rechazado o borrado antes no vuelve.
  4. `undo`: borra todo lo que entró por esa siembra y sus derivados (consolidaciones con la misma raíz; `store.delete`),
     sin dejar lápidas (deshacer no es «la persona borró esto») e invalida las páginas de la wiki que citen esas fuentes.

Seguridad: las líneas con instrucciones a un asistente, texto oculto o que piden saltarse permisos se descartan y se
informan (`core/untrusted_text`). Lo sembrado es memoria inferida: nunca reglas ni política. En incógnito no se siembra.
"""
from __future__ import annotations

import email
import email.policy
import email.utils
import json
import mailbox
import re
import secrets
import threading
import time
from collections import Counter
from pathlib import Path

FILE = "memory_seed.json"
TEXT_EXT = {".txt", ".md", ".markdown", ".rst", ".org", ".eml", ".mbox", ".text"}
MAX_FILES = 300
MAX_BYTES = 1024 * 1024
MAX_PROPOSALS = 80
_lock = threading.RLock()

_SALUDO = re.compile(r"^\s*(hola|buenos d[ií]as|buenas tardes|buenas|estimad[oa]s?|querid[oa]|hi|hello|hey|dear|bonjour|hallo|bon dia)\b",
                     re.I)
_DESPEDIDA = re.compile(r"^\s*(un saludo|saludos|un abrazo|gracias|muchas gracias|atentamente|cordialmente|best( regards)?|regards|"
                        r"kind regards|cheers|thanks|thank you|cordialement|viele gr[uü][ßs]e|salutacions)\b[^\n]{0,20}$", re.I)
_PROYECTO = re.compile(r"^\s*(?:#+\s*)?(?:proyecto|project|projet|projekt|projecte)\s*[:\-–]?\s*([A-ZÁÉÍÓÚÑ0-9][\w\- ]{1,40})\s*$", re.I)
_CONVENCION = re.compile(r"^\s*(?:[-*•]\s*)?((?:siempre|nunca|always|never|toujours|jamais|immer|niemals|sempre|mai)\b.{6,160})$", re.I)


def _files(paths: list) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        p = Path(p).expanduser()
        cand = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file()) if p.is_dir() else []
        for f in cand:
            if len(out) >= MAX_FILES:
                return out
            if f.is_symlink() or f.suffix.lower() not in TEXT_EXT or any(part.startswith(".") for part in f.parts[-3:]):
                continue
            try:
                if f.stat().st_size > MAX_BYTES:
                    continue
            except OSError:
                continue
            out.append(f)
    return out


def _fecha(f: Path, msg=None) -> str:
    if msg is not None and msg.get("Date"):
        try:
            return email.utils.parsedate_to_datetime(msg["Date"]).strftime("%Y-%m-%d")
        except (TypeError, ValueError):
            pass
    return time.strftime("%Y-%m-%d", time.gmtime(f.stat().st_mtime))


def _cuerpo(msg) -> str:
    try:
        parte = msg.get_body(preferencelist=("plain",)) if hasattr(msg, "get_body") else None
        return (parte.get_content() if parte is not None else msg.get_payload(decode=False)) or ""
    except Exception:                                   # noqa: BLE001 — un correo raro no tumba la siembra
        return ""


def _mensajes(f: Path) -> list:
    raw = f.read_bytes()
    if f.suffix.lower() == ".mbox":
        try:
            return [email.message_from_bytes(m.as_bytes(), policy=email.policy.default) for m in mailbox.mbox(str(f))]
        except Exception:                               # noqa: BLE001
            return []
    if f.suffix.lower() == ".eml" or re.match(rb"(From|To|Subject|Date):", raw[:200]):
        return [email.message_from_bytes(raw, policy=email.policy.default)]
    return []


def extract(paths: list, *, scope: str = "global") -> dict:
    """{proposals, ignored, files}. No escribe nada."""
    from app.security.untrusted_text import split_clean
    from app.memory.structure import es_sensible
    contactos: Counter = Counter()
    contacto_src: dict[str, tuple[str, str]] = {}
    saludos: Counter = Counter()
    despedidas: Counter = Counter()
    largos: list[int] = []
    estilo_src: tuple[str, str] | None = None
    props: list[dict] = []
    ignored: list[dict] = []
    vistos: set[str] = set()
    files = _files(paths)

    def add(kind, text, f: Path, fecha: str):
        clave = re.sub(r"\W+", " ", text.lower()).strip()
        if clave in vistos or es_sensible(text) or len(props) >= MAX_PROPOSALS:
            return
        vistos.add(clave)
        props.append({"id": f"p{len(props)}", "kind": kind, "text": text[:300], "source": f.name, "path": str(f), "date": fecha,
                      "scope": scope, "belief": "inferred", "status": "proposed", "mem_id": None})

    for f in files:
        try:
            msgs = _mensajes(f)
            texto_plano = "" if msgs else f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for msg in msgs:
            fecha = _fecha(f, msg)
            for h in ("To", "Cc"):
                for nombre, dire in email.utils.getaddresses([str(x) for x in msg.get_all(h, [])]):
                    if dire:
                        k = f"{nombre.strip() or dire} <{dire.lower()}>"
                        contactos[k] += 1
                        contacto_src.setdefault(k, (f.name, fecha))
            lineas, ign = split_clean(_cuerpo(msg))
            ignored += [{**i, "source": f.name} for i in ign]
            utiles = [x.strip() for x in lineas if x.strip() and not x.startswith(">")]
            if utiles and _SALUDO.match(utiles[0]):
                saludos[_SALUDO.match(utiles[0]).group(1).capitalize()] += 1
            for x in utiles[-4:]:
                m = _DESPEDIDA.match(x)
                if m:
                    despedidas[m.group(1).capitalize()] += 1
                    break
            frases = [s for s in re.split(r"[.!?]+\s", " ".join(utiles)) if len(s.split()) >= 3]
            largos += [len(s.split()) for s in frases]
            estilo_src = estilo_src or (f.name, fecha)
        if texto_plano:
            fecha = _fecha(f)
            lineas, ign = split_clean(texto_plano)
            ignored += [{**i, "source": f.name} for i in ign]
            for ln in lineas:
                m = _PROYECTO.match(ln)
                if m:
                    add("project", f"Proyecto en sus notas: {m.group(1).strip()}", f, fecha)
                    continue
                m = _CONVENCION.match(ln)
                if m:
                    add("convention", f"Convención anotada en {f.name}: «{m.group(1).strip().rstrip('.')}»", f, fecha)
    for k, n in contactos.most_common(15):
        if n >= 2:
            fn, fecha = contacto_src[k]
            add("contact", f"Contacto habitual: {k} ({n} mensajes)", Path(fn), fecha)
    if estilo_src and (saludos or despedidas or largos):
        partes = []
        if saludos:
            partes.append(f"saluda con «{saludos.most_common(1)[0][0]}»")
        if despedidas:
            partes.append(f"se despide con «{despedidas.most_common(1)[0][0]}»")
        if largos:
            partes.append(f"frases de unas {round(sum(largos) / len(largos))} palabras")
        add("style", "Estilo al escribir correos: " + ", ".join(partes), Path(estilo_src[0]), estilo_src[1])
    # `path` real solo para la fuente de las propuestas de archivos; las de correo agregadas citan el primer mensaje
    for p in props:
        if not Path(p["path"]).is_absolute():
            p["path"] = next((str(f) for f in files if f.name == p["source"]), p["source"])
    return {"proposals": props, "ignored": ignored[:100], "files": len(files)}


class SeedStore:
    def __init__(self, data_dir: Path | str):
        self.path = Path(data_dir) / FILE

    def _load(self) -> list[dict]:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return [x for x in d if isinstance(x, dict)] if isinstance(d, list) else []
        except (OSError, ValueError):
            return []

    def _save(self, items: list[dict]) -> None:
        from app.platform_support.fsutil import atomic_write_text
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps(items[-50:], ensure_ascii=False, indent=1))

    def create(self, paths: list, scope: str) -> dict:
        r = extract(paths, scope=scope)
        seed = {"id": "sd_" + secrets.token_hex(5), "created": time.time(), "scope": scope, "paths": [str(p) for p in paths],
                "status": "proposed", **r}
        with _lock:
            items = self._load()
            items.append(seed)
            self._save(items)
        return seed

    def list(self) -> list[dict]:
        return self._load()

    def get(self, sid: str) -> dict | None:
        return next((x for x in self._load() if x["id"] == sid), None)

    def put(self, seed: dict) -> None:
        with _lock:
            items = self._load()
            self._save([seed if x["id"] == seed["id"] else x for x in items])


async def accept(store, ss: SeedStore, sid: str, ids: list[str]) -> dict:
    seed = ss.get(sid)
    if seed is None:
        raise KeyError(sid)
    if seed["status"] == "undone":
        raise ValueError("undone")
    hechos, saltados = 0, 0
    for p in seed["proposals"]:
        if p["id"] not in ids or p["status"] != "proposed":
            continue
        if store.is_rejected_text(p["text"]) or store.is_tombstoned_text(p["text"]):   # lo rechazado o borrado no vuelve
            p["status"] = "skipped"
            saltados += 1
            continue
        mid = await store.add_fact(p["text"], source=f"seed:{p['source']}"[:120], category="general", origin="inferred",
                                   source_ref=f"seed:{sid}:{p['id']}", belief="inferred", evidence_kind="inference",
                                   scope=p["scope"], decide=False, by="siembra")
        if mid:
            p.update(status="accepted", mem_id=mid)
            hechos += 1
        else:
            p["status"] = "skipped"
            saltados += 1
    for p in seed["proposals"]:
        if p["status"] == "proposed" and p["id"] not in ids:
            p["status"] = "not_accepted" if ids else p["status"]
    seed["status"] = "applied"
    ss.put(seed)
    return {"accepted": hechos, "skipped": saltados}


async def undo(store, ss: SeedStore, sid: str, data_dir: Path | str | None = None) -> dict:
    seed = ss.get(sid)
    if seed is None:
        raise KeyError(sid)
    borrados = 0
    for p in seed["proposals"]:
        mid = p.get("mem_id")
        if p.get("status") != "accepted" or not mid:
            continue
        with store._lock:
            fila = store._db().execute("SELECT content FROM memories WHERE id=?", (mid,)).fetchone()
            ders = [r[0] for r in store._db().execute("SELECT content FROM memories WHERE root_id=? AND id<>?", (mid, mid))]
        if fila is not None:
            await store.delete(mid, by="deshacer siembra")           # también borra sus derivados (misma raíz)
            store._tomb_remove([mid], [fila["content"], *ders])        # deshacer no equivale a «la persona lo borró»
            borrados += 1 + len(ders)
        p.update(status="undone", mem_id=None)
    seed["status"] = "undone"
    ss.put(seed)
    invalidadas = 0
    if data_dir is not None:
        from app.memory import wiki
        invalidadas = wiki.invalidate_source(data_dir, f"seed:{sid}")
    return {"removed": borrados, "wiki_invalidated": invalidadas}
