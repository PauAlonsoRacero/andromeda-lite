"""
profile.py — Perfil de memoria unificado, estilo Claude.

A diferencia del store semántico (que guarda fragmentos de conversaciones para
poder buscarlas), el PERFIL es UN SOLO bloque de texto con lo que Andromeda sabe
del usuario de forma persistente: cómo se llama, en qué idioma quiere que le
hablen, con qué stack trabaja, sus preferencias.

Claves de diseño:
- Es texto cohesivo, no "declaraciones sueltas". La UI lo muestra como un único
  bloque editable, igual que la memoria de Claude.
- Los hechos automáticos van indexados por TOPIC (idioma, nombre, stack…). Al
  llegar uno nuevo del mismo topic, REEMPLAZA al anterior. Por eso "prefiero
  catalán" sustituye a "prefiero alemán" en vez de acumular ambos.
- El usuario puede editar el bloque entero a mano (campo `manual`). Lo que
  escribe manda y nunca se borra solo.

Persistencia: un JSON junto a la base de datos de memoria (sobrevive a reinicios
del .exe, donde localStorage no es fiable).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path

_lock = threading.Lock()

# Orden en que se renderizan los hechos para que el texto se lea natural.
_TOPIC_ORDER = ["nombre", "idioma", "stack", "rol", "ubicacion", "objetivo"]

# Detecta una frase de preferencia de idioma en texto libre, para poder limpiar
# un idioma viejo del bloque manual cuando llega uno nuevo desde el chat.
_LANG_LINE = re.compile(
    r"[^.\n]*\b(idioma|lengua|habl|respond|escrib)[^.\n]*"
    r"\b(español|castellano|catalán|catalan|inglés|ingles|alemán|aleman|"
    r"francés|frances|italiano|portugués|portugues|chino|japonés|japones)\b[^.\n]*\.?",
    re.IGNORECASE,
)


logger = logging.getLogger("andromeda.memory.profile")


def _norm_frase(t: str) -> str:
    import re as _re
    return _re.sub(r"\W+", " ", (t or "").casefold()).strip()


def _es_basura(frase: str) -> bool:
    """Un "hecho" que no aporta nada: "It please.", "Esto.", "Ok"."""
    import re as _re
    limpio = _re.sub(r"[\s\.,!¡¿?]+", " ", (frase or "")).strip().lower()
    # Sin regla de longitud: "Pau" o "Rust" son datos válidos y cortos. Solo se
    # descarta lo que es literalmente relleno.
    if not limpio:
        return True
    # Contradictorio: "Me gusta el color negro? lo odio." (guardado por una
    # versión anterior al pedir justo olvidarlo). Un gusto con un rechazo
    # explícito en la misma frase no es un gusto.
    if (_re.search(r"\b(me gusta|me encanta|i like|i love|j'aime|ich mag)\b", limpio)
            and _re.search(r"\b(lo odio|la odio|odio|detesto|no me gusta|i hate|hate it|"
                           r"don't like|je déteste|ich hasse)\b", limpio)):
        return True
    return bool(_re.fullmatch(
        r"(it|this|that|esto|eso|lo|please|por favor|porfavor|ok|vale)"
        r"( (please|por favor|porfavor|it|this))*", limpio))


def _prune_metadata(data: dict) -> None:
    """Una clave olvidada tampoco debe conservar el origen, fecha o fijación."""
    facts = data.get("facts", {})
    for field in ("meta", "origin"):
        values = data.get(field)
        if isinstance(values, dict):
            for key in values.keys() - facts.keys():
                del values[key]
    if "core" in data:
        keys = data["core"] if isinstance(data["core"], list) else []
        data["core"] = [key for key in keys if isinstance(key, str) and key in facts]


class MemoryProfile:
    """Perfil de memoria persistente del usuario (un único bloque de texto)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.last_rewrites: list[tuple[str, str]] = []                    # olvido con sustitución: (antes, después)
        self._cache: tuple[tuple[int, int, int], dict] | None = None     # PERF-2: (firma del archivo, datos ya limpios)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:      # disco de solo lectura: _write lo tolera después
            logger.warning(f"No se pudo crear la carpeta del perfil: {exc}")

    # ── E/S ──────────────────────────────────────────────────────────────────
    def _read(self) -> dict:
        """PERF-2: el perfil se leía, parseaba y consolidaba varias veces por mensaje (≈1,5 ms con 120 datos cada vez). Se
        guarda lo leído con la firma del archivo (mtime_ns, tamaño, inodo): cualquier escritura —propia, de otro proceso o
        a mano— cambia la firma y se vuelve a leer. Se devuelve siempre una copia: quien la modifica no toca la caché."""
        import copy
        try:
            st = self.path.stat()
        except OSError:
            self._cache = None
            return {"facts": {}, "manual": "", "updated_at": None}
        firma = (st.st_mtime_ns, st.st_size, st.st_ino)
        c = self._cache
        if c is not None and c[0] == firma:
            return copy.deepcopy(c[1])
        data = self._read_disk()
        try:
            st2 = self.path.stat()
            firma2 = (st2.st_mtime_ns, st2.st_size, st2.st_ino)
        except OSError:
            firma2 = None
        if data.get("_ok") and firma2 is not None:
            data.pop("_ok", None)
            self._cache = (firma2, copy.deepcopy(data))     # firma DESPUÉS de una posible limpieza escrita en _read_disk
        else:
            data.pop("_ok", None)
            self._cache = None
        return data

    def _read_disk(self) -> dict:
        if not self.path.exists():
            return {"facts": {}, "manual": "", "updated_at": None}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            data.setdefault("facts", {})
            data.setdefault("manual", "")
            data.setdefault("updated_at", None)
            # Limpieza de hechos basura guardados por versiones anteriores del
            # extractor (p. ej. "It please." de "remember it please"). El
            # extractor ya no los genera, pero los antiguos seguían guardados y
            # se inyectaban en CADA mensaje.
            basura = [k for k, v in data["facts"].items() if _es_basura(v)]
            from app.memory.consolidate import consolidate_data
            if consolidate_data(data) and not basura:
                try:
                    self._write(data)
                except Exception:                         # noqa: BLE001
                    pass
            if basura:
                for k in basura:
                    data["facts"].pop(k, None)
                try:
                    self._write(data)
                except Exception:                         # noqa: BLE001
                    pass
            _prune_metadata(data)
            data["_ok"] = True
            return data
        except Exception:
            return {"facts": {}, "manual": "", "updated_at": None}

    def _write(self, data: dict, *, strict: bool = False) -> None:
        """Persiste el perfil. Un fallo de disco no puede romper el chat.

        Si el disco está lleno o falta permiso, se registra y se continúa en vez
        de propagar la excepción hasta la petición del usuario. Con `strict=True`
        (operaciones de varios datos que deben ser todo-o-nada) el error se propaga.
        """
        _prune_metadata(data)
        data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self._cache = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
            _awt(self.path, json.dumps(data, ensure_ascii=False, indent=2))
        except OSError as exc:
            if strict:
                raise
            logger.warning(f"No se pudo guardar el perfil de memoria: {exc}")

    @staticmethod
    def _soltar_copias() -> None:
        """Las conversaciones abiertas releen la memoria en su siguiente turno."""
        from app.memory.frozen import frozen_memory
        frozen_memory().clear()

    # ── Operaciones ────────────────────────────────────────────────────────────
    def upsert_fact(self, topic: str, sentence: str, origin: str | None = None) -> None:
        """Inserta o REEMPLAZA el hecho de un topic. Garantiza no acumular
        contradicciones (idioma alemán → catalán reemplaza, no se suma)."""
        from app.memory.normalize import clean_fact
        sentence = clean_fact(sentence, capitalize=False)
        if not topic or not sentence or _es_basura(sentence):
            return
        with _lock:
            data = self._read()
            # Claves antiguas (slug del texto) del MISMO tema y la misma frase: se sustituyen, no se duplican.
            base = topic.split(":", 1)[0]
            norm = _norm_frase(sentence)
            for k in [k for k, v in data["facts"].items()
                      if k != topic and k.split(":", 1)[0] == base and ":" in k and _norm_frase(v) == norm]:
                del data["facts"][k]
                data.get("meta", {}).pop(k, None)
            from app.memory.consolidate import canonical, lang_statement
            orden = lang_statement(sentence)
            if orden:                                  # una sola orden de idioma: la nueva sustituye a CUALQUIER anterior
                for k in [k for k, v in data["facts"].items() if k != topic and lang_statement(v)]:
                    data["facts"].pop(k, None)
                    data.get("meta", {}).pop(k, None)
                topic = "idioma"
                sentence = canonical(*orden)
            data["facts"][topic] = sentence
            if origin and origin != "user":
                data.setdefault("origin", {})[topic] = origin          # quién lo escribió («ai» → el usuario puede revisarlo)
            else:
                data.get("origin", {}).pop(topic, None)
            # Fecha por dato: la vista de memoria muestra "Última actualización".
            import time as _t
            data.setdefault("meta", {})[topic] = _t.time()
            # Si el topic es 'idioma', limpiar cualquier preferencia de idioma
            # antigua que viviera en el texto manual (caso: el usuario escribió
            # "prefiero alemán" a mano y luego dijo "catalán" en el chat).
            if topic == "idioma" and data.get("manual"):
                data["manual"] = _LANG_LINE.sub("", data["manual"]).strip()
            self._write(data)

    def replace_facts(self, quitar: list[str], nuevos: dict[str, str]) -> None:
        """Quita y añade varios datos con UNA lectura y UNA escritura (todo o nada)."""
        with _lock:
            data = self._read()
            for k in quitar:
                data["facts"].pop(k, None)
                data.get("meta", {}).pop(k, None)
            ahora = time.time()
            for k, v in nuevos.items():
                if v and not _es_basura(v):
                    data["facts"][k] = v
                    data.setdefault("meta", {})[k] = ahora
            self._write(data, strict=True)
        if quitar:
            self._soltar_copias()

    def delete_fact(self, topic: str) -> bool:
        with _lock:
            data = self._read()
            if topic in data["facts"]:
                del data["facts"][topic]
                data.get("meta", {}).pop(topic, None)
                self._write(data)
                self._soltar_copias()
                return True
        return False

    def set_manual(self, text: str) -> None:
        """El usuario edita el bloque entero a mano. Su texto manda."""
        with _lock:
            data = self._read()
            antes = data.get("manual") or ""
            data["manual"] = (text or "").strip()
            data["manual_ts"] = time.time()
            self._write(data)
        if antes and antes not in data["manual"]:
            self._soltar_copias()

    # ── núcleo fijado (memoria por capas, opt-in) ────────────────────────────────
    MAX_CORE = 8
    MAX_CORE_CHARS = 800

    def get_core(self) -> list[str]:
        """Claves fijadas que aún existen (si se borra un dato, deja de estar en el núcleo)."""
        data = self._read()
        return [k for k in data.get("core", []) if k in data["facts"]]

    def set_core(self, keys: list[str]) -> list[str]:
        """Fija hasta MAX_CORE datos (sin repetidos, que existan y no sean sensibles, y dentro del tope de caracteres).
        Lanza ValueError si algo no cabe: no se recorta en silencio."""
        from app.memory.structure import es_sensible
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            raise ValueError("keys debe ser una lista de claves")
        keys = list(dict.fromkeys(keys))
        if len(keys) > self.MAX_CORE:
            raise ValueError(f"el núcleo admite como máximo {self.MAX_CORE} datos")
        with _lock:
            data = self._read()
            total = 0
            for k in keys:
                if k not in data["facts"]:
                    raise ValueError(f"no existe el dato «{k}»")
                if es_sensible(data["facts"][k]):
                    raise ValueError("los datos sensibles no se pueden fijar en el núcleo")
                total += len(data["facts"][k])
            if total > self.MAX_CORE_CHARS:
                raise ValueError(f"el núcleo supera {self.MAX_CORE_CHARS} caracteres")
            data["core"] = keys
            self._write(data, strict=True)
        return keys

    def clear(self) -> None:
        with _lock:
            self._write({"facts": {}, "manual": "", "updated_at": None})
        self._soltar_copias()

    def clear_facts(self) -> int:
        """Borra lo aprendido de las conversaciones. Devuelve cuántos datos.

        Las notas escritas a mano en Ajustes se conservan: son configuración
        deliberada del usuario, no algo que la IA haya ido recogiendo.
        """
        with _lock:
            data = self._read()
            n = len(data.get("facts", {}))
            data["facts"] = {}
            data["meta"] = {}
            self._write(data)
        self._soltar_copias()
        return n

    def forget_matching(self, texto: str) -> list[str]:
        """Olvida los datos que mencionan lo indicado ("olvida que me gusta el azul").

        Coincide por palabras con significado, para que "el azul" encuentre
        "Me gusta el color azul". Devuelve las frases eliminadas.
        """
        # AUD-MEM-03: antes bastaba UNA palabra de ≥ 3 letras en común («olvida que me gusta el color azul» se llevaba
        # «Mi color favorito es el rojo»). Mismo criterio que el almacén semántico (ranking.mentions).
        # Olvido con sustitución (DECISIONES 30-nov): si el dato trae «ya no X, ahora Y» y se puede separar, se queda solo con
        # lo vigente («Vivo en Bolonia») en vez de borrarse entero. Lo devuelto describe lo OLVIDADO (para el aviso al modelo):
        # la frase entera si se borró, o la parte antigua si se reescribió. `last_rewrites` deja (antes, después) para quien llama.
        from app.memory.ranking import forget_terms, mentions, vigente_tras_olvido
        claves = forget_terms(texto)
        self.last_rewrites = []
        if not claves:
            return []
        eliminadas = []
        with _lock:
            data = self._read()
            for k, frase in list(data.get("facts", {}).items()):
                if mentions(claves, frase):
                    vigente = vigente_tras_olvido(claves, frase)
                    if vigente:
                        data["facts"][k] = vigente
                        self.last_rewrites.append((frase, vigente))
                        eliminadas.append(_parte_olvidada(frase, vigente))
                    else:
                        eliminadas.append(frase)
                        data["facts"].pop(k)
            if eliminadas:
                self._write(data)
        if eliminadas:
            self._soltar_copias()
        return eliminadas

    # ── Lectura / render ────────────────────────────────────────────────────────
    def get(self) -> dict:
        data = self._read()
        return {
            "manual": data["manual"],
            "facts": data["facts"],
            "origin": data.get("origin", {}),
            "text": self.render(data),
            "updated_at": data["updated_at"],
            "is_empty": not data["manual"] and not data["facts"],
        }

    def render(self, data: dict | None = None) -> str:
        """Devuelve el perfil como UN bloque de texto cohesivo (estilo Claude)."""
        data = data or self._read()
        parts: list[str] = []
        facts = data.get("facts", {})
        if data.get("manual"):
            from app.memory.consolidate import manual_sin_conflicto
            m = manual_sin_conflicto(data["manual"], facts, data.get("meta", {}), float(data.get("manual_ts") or 0))
            if m.strip():
                parts.append(m.strip())
        # Orden estable: primero los topics conocidos, luego el resto.
        ordered = [t for t in _TOPIC_ORDER if t in facts]
        ordered += [t for t in facts if t not in _TOPIC_ORDER]
        for t in ordered:
            s = facts[t].strip()
            if s:
                parts.append(s if s.endswith((".", "!", "?")) else s + ".")
        return "\n".join(parts).strip()

def _parte_olvidada(frase: str, vigente: str) -> str:
    """«Ya no vivo en Lyon, ahora vivo en Bolonia» − «Vivo en Bolonia» → «Ya no vivo en Lyon» (lo que se ha olvidado)."""
    i = frase.lower().find(vigente.lower())
    resto = (frase[:i] + " " + frase[i + len(vigente):]) if i >= 0 else frase
    resto = re.sub(r"\b(ahora|ara|now|pero|però|but|y|and)\s*$", "", re.sub(r"\s+", " ", resto).strip(" ,;:.")).strip(" ,;:.")
    return resto or frase


from app.memory.normalize import trace_methods as _trace  # noqa: E402

_trace(MemoryProfile, "memoria", ("upsert_fact", "replace_facts", "delete_fact", "set_manual", "clear", "clear_facts", "forget_matching", "set_core"))
