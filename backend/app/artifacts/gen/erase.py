"""erase.py — borrar es borrar. Una orden de borrado que se entiende sin duda («borra el título», «quita la tercera diapositiva»,
«elimina la columna Precio») se resuelve AQUÍ, sin modelo: es inmediata, no toca nada más y no puede fallar a medias.

`resolve` devuelve el contenido ya sin lo pedido, o `None` si hace falta el modelo (la orden pide además otra cosa, o señala algo por su
significado). Con el modelo, `check` comprueba después que de verdad se ha quitado algo. Entiende es, ca, en, de, fr y zh."""
from __future__ import annotations

import copy
import re
import unicodedata

from app.artifacts.gen.base import Built, GenError

_VERBO = (r"borra(?:me|r|lo|la|los|las)?|elimina(?:me|r|lo|la|los|las)?|quita(?:me|r|le|les|lo|la|los|las)?|sup?prim(?:e|ir|eix|er|ez)|vacia(?:r|lo|la)?|esborra(?:r|'l|-ho)?|treu(?:re|-ne)?|buida(?:r)?|"
          r"delete|remove|erase|clear|drop|get rid of|losch(?:e|en)?|loesch(?:e|en)?|entfern(?:e|en)?|enlev(?:e|er|ez)|efface(?:r|z)?|retir(?:e|er|ez)|vide(?:r|z)?")
_CORTESIA = (r"(?:(?:por favor|porfa|please|si us plau|bitte|s'?il (?:te|vous) plait|oye|vale|ok|okey|ahora|now|ara|jetzt)[\s,]+|"
             r"(?:puedes|podrias|quiero que|quiero|necesito que|necesito|can you|could you|i want you to|i want to|pots|podries|vull que|vull|kannst du|peux-tu|pouvez-vous|je veux)\s+)*")
_ORDEN = re.compile(rf"^\W*{_CORTESIA}(?:me\s+|you\s+)?(?P<v>{_VERBO})\b[\s,:]*(?P<o>.*)$", re.S)
_ZH = re.compile(r"^\W*(?:请|帮我|把)*\s*(?:(?P<v>删除|删掉|删去|去掉|移除|清空|清除)(?P<o>.*)|(?P<o2>.+?)(?P<v2>删除|删掉|删去|去掉|移除|清空)[吧掉了]*)\W*$", re.S)
# Si además pide otra cosa, no es (solo) un borrado: decide el modelo.
_ADEMAS = re.compile(r"\b(?:y|e|and|i|und|et|pero|but|luego|despues|then)\s+(?:\w+\s+){0,2}?(?:pon|ponle|anade|anadir|cambia|crea|haz|escribe|reemplaza|sustituye|mueve|agrega|mete|deja|resume|add|put|replace|change|make|write|move|create|"
                     r"posa|afegeix|canvia|fes|fuge|ersetze|schreib|ajoute|mets|remplace)\w*|\b(?:en lugar|en vez|instead)\b")
# Señala algo por su significado o con excepciones: hay que leer el contenido, así que también decide el modelo.
_LEER = re.compile(r"\b(?:excepto|menos|salvo|except|but not|excepte|tret|ausser|sauf|solo deja|deja solo|repetid\w*|duplicad\w*|duplicate\w*|que (?:habl|dig|dic|trat|sea|este|no |teng|contien)\w*|about|that|which|mention)\b")
_TODO = r"(?:tod[oa]s?|todo el|all|every|everything|tots?|totes|alle[sn]?|tous|toutes|tout|entero|entera|completo|completa|全部|所有)"
_CONTENIDO = r"(?:contenido|texto|documento|doc|presentacion|hoja|tabla|pizarra|diseno|panel|lienzo|pagina|content|text|document|presentation|deck|sheet|board|canvas|dashboard|contingut|full|pissarra|inhalt|contenu|内容|文档)"
_ART = r"(?:(?:el|la|los|las|lo|un|una|the|this|that|these|those|els|les|l|der|die|das|den|dem|le|al|del|de|d|of|from|en|in|on|a|to|este|esta|estos|estas|ese|esa|mi|my|es|aquest|aquesta|ce|cette|diese[nrs]?)\s+|l'|d'|')"
_QUE = {
    "titulo": r"titulos?|titols?|titles?|titel|titres?|标题", "subtitulo": r"subtitulos?|subtitols?|subtitles?|untertitel|sous-titres?|subheadings?|副标题|小标题",
    "encabezado": r"encabezados?|encapcalaments?|headings?|headers?|cabeceras?|uberschrift(?:en)?|en-tetes?|titulos de seccion(?:es)?|section titles?",
    "portada": r"portada|cover(?: page)?|caratula|deckblatt|(?:page de )?couverture|封面", "indice": r"indice|index|tabla de contenidos?|table of contents|toc|inhaltsverzeichnis|sommaire|table des matieres|目录",
    "numeros": r"numeros? de pagina|numeracion|page numbers?|numeros? de pagina|seitenzahl(?:en)?|numeros? de page|页码",
    "tabla": r"tablas?|taul(?:a|es)|tables?|tabelle[n]?|tableau(?:x)?|表格?", "imagen": r"imagen(?:es)?|imatges?|images?|pictures?|photos?|fotos?|bild(?:er)?|图片|图像",
    "grafico": r"graficos?|graficas?|grafics?|charts?|graphs?|diagramm[e]?|graphiques?|图表", "lista": r"listas?|llistes?|llista|lists?|listen?|listes?|列表",
    "aviso": r"avisos?|recuadros?|llamadas?|callouts?|hinweise?|encadres?|提示框?", "nota_pie": r"notas? al pie|notes? al peu|footnotes?|fussnoten?|notes? de bas de page|脚注",
    "salto": r"saltos? de pagina|salts? de pagina|page breaks?|seitenumbruche?|sauts? de page|分页符", "codigo": r"codigo|bloques? de codigo|codi|code(?: blocks?)?|代码块?",
    "parrafo": r"parrafos?|paragrafs?|paragraphs?|absatze?|absatz|paragraphes?|段落?", "seccion": r"seccion(?:es)?|apartados?|capitulos?|seccions?|apartats?|sections?|chapters?|abschnitte?|sections?|chapitres?|章节?|部分",
    "diapo": r"diapositiv(?:as?|es)|slides?|transparencias?|laminas?|folien?|diapos?|幻灯片|页", "notas": r"notas?(?: del orador| del presentador| de voz)?|speaker notes?|notes?|notizen|备注|注释",
    "puntos": r"puntos?|vinetas?|bullets?(?: points?)?|punts?|vinyetes|aufzahlung(?:en)?|puces|要点", "cifra": r"cifras?|kpis?|xifres?|metricas?|kennzahlen|chiffres?|指标", "cita": r"citas?|cites?|quotes?|zitate?|citations?|引用",
    "fuente": r"fuentes?|fonts?|sources?|quellen?|来源", "fila": r"filas?|fil(?:a|es)|rows?|zeilen?|lignes?|行", "columna": r"columnas?|column(?:a|es|s)?|spalten?|colonnes?|列",
    "celda": r"celdas?|cel·?les|cells?|zellen?|cellules?|rango|range|单元格", "pestana": r"pestanas?|hojas?|pestanyes|pestanya|tabs?|sheets?|worksheets?|blatter|blatt|tabellenblatter|onglets?|feuilles?|工作表|标签页",
    "formato": r"formatos?|colores?|estilos?|format(?:ting|s)?|colou?rs?|highlight(?:ing|s)?|resaltados?|formats?|格式|颜色", "filtro": r"filtros?|filters?|filtres?|筛选",
    "texto": r"textos?|texts?|texte?|文字|文本", "forma": r"formas?|figuras?|formes?|shapes?|formen|形状", "linea": r"lineas?|linies|lines?|linien?|lignes?|线条?", "fondo": r"fondo|fons|background|hintergrund|arriere-plan|背景",
    "lienzo": r"lienzos?|llencos?|artboards?|canvas(?:es)?|leinwand|画板", "conexion": r"conexion(?:es)?|conectores?|flechas?|enlaces?|connexions?|fletxes|connections?|connectors?|arrows?|links?|pfeile?|verbindungen?|fleches?|连接线?|箭头",
    "grupo": r"grupos?|marcos?|grups?|groups?|frames?|gruppen?|groupes?|组|分组", "widget": r"widgets?|elementos?|tarjetas?|elements?|cards?|组件"}
_ORD = {"primer": 1, "primera": 1, "primero": 1, "first": 1, "primeros": 1, "erste": 1, "ersten": 1, "premier": 1, "premiere": 1, "segundo": 2, "segunda": 2, "segon": 2, "segona": 2, "second": 2, "zweite": 2, "zweiten": 2, "deuxieme": 2,
        "tercer": 3, "tercera": 3, "tercero": 3, "third": 3, "dritte": 3, "dritten": 3, "troisieme": 3, "cuarto": 4, "cuarta": 4, "quart": 4, "quarta": 4, "fourth": 4, "vierte": 4, "quatrieme": 4,
        "quinto": 5, "quinta": 5, "fifth": 5, "cinque": 5, "cinquena": 5, "sexto": 6, "sexta": 6, "sixth": 6, "septimo": 7, "septima": 7, "seventh": 7, "octavo": 8, "octava": 8, "eighth": 8,
        "ultimo": -1, "ultima": -1, "last": -1, "darrer": -1, "darrera": -1, "letzte": -1, "letzten": -1, "dernier": -1, "derniere": -1, "penultimo": -2, "penultima": -2}
_ESTO = re.compile(r"^(?:esto|eso|este|esta|it|this|that|aixo|das|es|ca|ceci|lo seleccionado|la seleccion|lo que (?:he|tengo) seleccionad[oa]|the selection|selection|selected(?: text)?|la seleccio|die auswahl|la selection|"
                   r"(?:est[ea]|this|aquest[a]?|diese[nrs]?|cette?|la|el|the) (?:parrafo|bloque|texto|celdas?|rango|paragraph|block|text|cells?|range|paragraf|bloc|absatz)(?: seleccionad[oa]s?)?|这个?|选中的?内容?)?$")


def norm(t: str) -> str:
    """Minúsculas, sin acentos ni signos de cierre, con espacios sencillos."""
    s = unicodedata.normalize("NFKD", str(t or "").replace("’", "'").replace("ß", "ss")).encode("utf-8").decode()
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    return " ".join(s.split()).strip(" .!¡?¿。！,;:")


def is_delete(ask: str) -> bool:
    """¿La petición es un borrado y nada más?"""
    t = norm(ask)
    return bool((_ORDEN.match(t) and not _ADEMAS.search(t)) or _ZH.match(t))


def _objeto(ask: str) -> str | None:
    t = norm(ask)
    if (m := _ZH.match(t)):
        o = m["o"] if m["o"] is not None else m["o2"]
        return "全部" if (m["v"] or m["v2"]) == "清空" and not o.strip() else o.strip()
    m = _ORDEN.match(t)
    if not m or _ADEMAS.search(t) or _LEER.search(t):
        return None
    o = re.sub(r"[\s,]+(?:por favor|please|si us plau|bitte|s'il (?:te|vous) plait|ya)$|,\s*(?:gracias|thanks)$", "", m["o"]).strip()
    if not o:
        v = m["v"]
        return "todo" if v.startswith(("vaci", "clear", "buid", "vid")) else "esto" if v.endswith(("lo", "la", "los", "las")) else ""
    return "todo " + o if m["v"].startswith(("vaci", "buid")) and re.fullmatch(rf"{_ART}*{_CONTENIDO}", o) else o


def _es(que: str, o: str) -> bool:
    """¿El objeto es exactamente «(todos) (los) X»?"""
    return bool(re.fullmatch(rf"(?:{_TODO}\s*(?:the\s+|de\s+)?)?{_ART}*(?:{_QUE[que]})(?:\s*{_TODO})?", o))


def _plural(que: str, o: str) -> bool:
    return bool(re.search(rf"\b{_TODO}\b|全部|所有|\b(?:los|las|els|les|die|des|ses)\s+(?:{_QUE[que]})(?:$|\W)", o)) or bool(re.match(r"^(?:titles|headings|images|charts|tables|lists|notes|links|arrows|groups|filters|shapes|quotes|callouts|page breaks)\b", o))


def _todo(o: str) -> bool:
    return bool(re.fullmatch(rf"{_TODO}|{_ART}*{_TODO}\s*{_ART}*(?:{_CONTENIDO})?(?:\s+{_ART}*{_CONTENIDO})?|{_ART}*{_CONTENIDO}\s+(?:entero|entera|completo|completa|whole|entire)|(?:the )?(?:whole|entire) {_CONTENIDO}|{_ART}*(?:contenido|content|contingut|inhalt|contenu)(?:\s+{_ART}*{_CONTENIDO})?|全部内容?|所有内容", o))


def _numeros(o: str, total: int) -> list[int]:
    """Los que nombra: «3», «3 y 5», «2 a 4», «la última», «las dos últimas». Base 1; fuera de rango → GenError."""
    out: list[int] = []
    cuantos = {"dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "two": 2, "three": 3, "four": 4, "five": 5}
    if (m := re.search(rf"(\d+|{'|'.join(cuantos)})\s+(?:(?:{_QUE['diapo']}|{_QUE['fila']}|{_QUE['columna']}|{_QUE['parrafo']})\s+)?(primer[oa]?s|ultim[oa]s|last|first|darrer[ae]?s)|(primer[oa]?s|ultim[oa]s|last|first|darrer[ae]?s)\s+(\d+|{'|'.join(cuantos)})\b", o)):
        n = m[1] or m[4]
        n = min(total, cuantos.get(n) or int(n))
        return list(range(1, n + 1)) if (m[2] or m[3])[0] in "pf" else list(range(total - n + 1, total + 1))
    for m in re.finditer(r"(\d{1,4})\s*(?:-|–|a|al|to|hasta|bis|fins a)\s*(?:la |the )?(\d{1,4})(?!\w)|(?<![\w.,])(\d{1,4})(?![\w%€$]|[.,]\d)|第([一二三四五六七八九十]|\d+)", o):
        if m[1]:
            out += list(range(int(m[1]), int(m[2]) + 1))[:2000]
        elif m[4]:
            out.append("一二三四五六七八九十".find(m[4]) + 1 or int(m[4]))
        else:
            out.append(int(m[3]))
    out += [total + 1 + k if (k := _ORD[w]) < 0 else k for w in re.findall(r"\w+", o) if w in _ORD]
    if re.search(r"最后一", o):
        out.append(total)
    if any(not 1 <= n <= total for n in out):
        raise GenError("not_there", f"{next(n for n in out if not 1 <= n <= total)} / {total}")
    return sorted(set(out))


def _nombre(o: str, que: str) -> str:
    """Lo que va detrás del tipo: «la sección Conclusiones» → «conclusiones»."""
    m = re.match(rf"^{_ART}*(?:{_QUE[que]})\s+(?:{_ART}|llamad[oa]\s+|titulad[oa]\s+|named\s+|called\s+|sobre\s+)*(.+)$", o)
    return m[1].strip(" \"'«»“”") if m else ""


def _unico(pares: list[tuple[int, str]], nombre: str) -> int | None:
    """El único que se llama así (exacto; si no, el único que lo contiene)."""
    nombre = norm(nombre.strip(" \"'«»“”"))
    if len(nombre) < 2:
        return None
    limpio = [(i, re.sub(r"^[\d.)\s]+(?=\D)", "", norm(re.sub(r"[*`]", "", t)))) for i, t in pares]
    for bien in (lambda t: t == nombre, lambda t: re.search(rf"(?<!\w){re.escape(nombre)}(?!\w)", t)):
        hay = [i for i, t in limpio if bien(t)]
        if len(hay) == 1:
            return hay[0]
        if hay:
            return None
    return None


def _hecho(content: dict, n: int, unidad: str) -> Built:
    return Built(content, counts={unidad: n, "removed": n})


# ── documentos ──
def _docs(o: str, c: dict, ref: dict | None) -> Built | None:
    b = list(c.get("blocks") or [])
    out = copy.deepcopy(c)

    def sin(fuera: set[int], **campos) -> Built | None:
        cambia = {k: v for k, v in campos.items() if c.get(k) != v}
        if not fuera and not cambia:
            raise GenError("not_there")
        out.update(cambia)
        out["blocks"] = [x for i, x in enumerate(b) if i not in fuera] or [{"type": "paragraph", "text": ""}]
        return _hecho(out, len(fuera) + bool(cambia), "blocks")
    cab = [(i, str(x.get("text") or "")) for i, x in enumerate(b) if x["type"] == "heading"]
    if _ESTO.match(o):
        if not ref or ref.get("kind") != "block":
            return None
        i = next(i for i, x in enumerate(b) if x.get("id") == ref["block"])
        txt = str(b[i].get("text") or "")
        s, e = ref.get("start", 0), ref.get("end", 0)
        if e > s and (s, e) != (0, len(txt)):                             # solo el trozo marcado
            out["blocks"] = [*b[:i], {**b[i], "text": re.sub(r"  +", " ", txt[:s] + txt[e:]).strip()}, *b[i + 1:]]
            return _hecho(out, 1, "blocks")
        return sin({i})
    if _todo(o):
        return sin(set(range(len(b))), show_title=False, cover=False)
    titulo = {cab[0][0]} if cab and b[cab[0][0]].get("level", 1) == 1 and (cab[0][0] == 0 or norm(cab[0][1]) == norm(c.get("title"))) else set()
    if _es("titulo", o) or re.fullmatch(rf"(?:{_TODO}\s*(?:the\s+)?)?{_ART}*(?:(?:{_QUE['titulo']})\s+{_ART}*(?:principal|main|documento?|document|inicial|dokuments?)|(?:document|main) titles?)|文档标题", o):
        if _plural("titulo", o):                                          # «los títulos»: el del documento y los de cada sección
            return sin({i for i, _ in cab}, show_title=False, cover=False)
        return sin(titulo, show_title=False, cover=False)
    if _es("encabezado", o):
        return sin({i for i, _ in cab} - (titulo if not _plural("encabezado", o) else set()) or titulo)
    if _es("subtitulo", o):
        return sin({i for i, _ in cab if b[i].get("level", 1) > 1})
    if _es("portada", o):
        return sin(set(), cover=False)
    if _es("indice", o):
        return sin({i for i, x in enumerate(b) if x["type"] == "toc"})
    if _es("numeros", o):
        return sin(set(), page_numbers=False)
    for que, tipo in (("tabla", "table"), ("imagen", "image"), ("grafico", "chart"), ("lista", "list"), ("aviso", "callout"), ("nota_pie", "footnote"), ("salto", "page_break"), ("codigo", "code"), ("parrafo", "paragraph")):
        if not re.search(rf"(?<![a-z0-9])(?:{_QUE[que]})(?![a-z0-9])", o):
            continue
        hay = [i for i, x in enumerate(b) if x["type"] == tipo and (tipo != "paragraph" or str(x.get("text") or "").strip())]
        resto = re.sub(rf"(?<![a-z0-9])(?:{_QUE[que]})(?![a-z0-9])", " ", o)
        if (ns := _numeros(o, len(hay))) and _solo_numeros(resto):
            return sin({hay[n - 1] for n in ns})
        if _es(que, o) and (len(hay) == 1 or _plural(que, o)):
            return sin(set(hay))
        return None
    # una sección con todo lo que lleva dentro
    nivel = min((b[i].get("level", 1) for i, _ in cab if i not in titulo), default=1)
    nombre = _nombre(o, "seccion")
    if re.match(rf"^{_ART}*(?:{_QUE['titulo']}|{_QUE['encabezado']})\s+\S", o) and not nombre:
        k = _unico(cab, _nombre(o, "titulo") or _nombre(o, "encabezado"))
        return sin({k}) if k is not None else None
    principales = [i for i, _ in cab if i not in titulo and b[i].get("level", 1) == nivel]
    ks: list[int] = []
    if re.search(rf"(?<![a-z0-9])(?:{_QUE['seccion']})(?![a-z0-9])", o) and _solo_numeros(re.sub(rf"(?<![a-z0-9])(?:{_QUE['seccion']})(?![a-z0-9])", " ", o)):
        ks = [principales[n - 1] for n in _numeros(o, len(principales))]
    elif (k := _unico([x for x in cab if x[0] not in titulo], nombre or re.sub(rf"^{_ART}+", "", o))) is not None:
        ks = [k]
    fuera: set[int] = set()
    for k in ks:
        fin = next((j for j in range(k + 1, len(b)) if b[j]["type"] == "heading" and b[j].get("level", 1) <= b[k].get("level", 1)), len(b))
        fuera |= set(range(k, fin))
    return sin(fuera) if fuera else None


def _solo_numeros(resto: str) -> bool:
    """Quitados el tipo y los números, ¿no queda nada que no se haya entendido?"""
    t = re.sub(r"第[一二三四五六七八九十\d]+[个张页行列]?|最后一?[个张页行列]?", " ", resto)
    sobra = [w for w in re.findall(r"[^\W\d_]+", t) if w not in _ORD and not re.fullmatch(
        r"el|la|los|las|the|els|les|l|de|del|y|e|i|and|a|al|to|hasta|bis|fins|und|et|numeros?|number|die|der|das|den|le|"
        r"dos|tres|cuatro|cinco|two|three|four|five|primer[oa]?s|ultim[oa]s|darrer[ae]?s|du|des", w)]
    return not sobra


# ── presentaciones ──
_CAMPOS = {"titulo": ("title",), "subtitulo": ("subtitle",), "notas": ("notes",), "imagen": ("image", "image_ref"), "tabla": ("table",), "grafico": ("chart",), "puntos": ("bullets", "left", "right"),
           "cifra": ("kpis",), "cita": ("quote", "author"), "fuente": ("source",), "lista": ("bullets", "left", "right")}


def clear_slide(s: dict, campos: tuple[str, ...]) -> dict:
    """La diapositiva sin esos campos. El diseño que se queda sin su contenido pasa a uno que sí puede mostrarse."""
    s = {k: v for k, v in s.items() if k not in campos}
    s.setdefault("title", "")
    pide = {"table": ("table",), "chart": ("chart",), "quote": ("quote",), "kpi": ("kpis",), "timeline": ("steps",), "image": ("image", "image_ref"), "two_columns": ("left", "right"), "bullets": ("bullets",), "cards": ("cards",),
            "agenda": ("bullets",)}.get(s["layout"], ())
    if pide and not any(s.get(k) for k in pide):
        s["layout"] = "bullets" if s.get("bullets") else "section"
    return s


def _slides(o: str, c: dict, ref: dict | None) -> Built | None:
    sl = c.get("slides") or []
    out = copy.deepcopy(c)
    act = ref["slide"] + 1 if ref and ref.get("kind") == "slide_field" else None
    if _ESTO.match(o):
        if act is None:
            return None
        campo = re.split(r"[./\[]", ref.get("field", ""))[0]
        m = re.match(r"^(\w+)[./\[](\d+)", ref.get("field", ""))
        s = out["slides"][act - 1]
        if m and isinstance(s.get(m[1]), list) and int(m[2]) < len(s[m[1]]) > 1:
            del s[m[1]][int(m[2])]
        elif campo in s:
            out["slides"][act - 1] = clear_slide(s, (campo,))
        else:
            return None
        return _hecho(out, 1, "slides")
    if _todo(o):
        out["slides"] = [{"layout": "title", "title": ""}]
        return _hecho(out, len(sl), "slides")
    diapo = rf"(?<![a-z0-9])(?:{_QUE['diapo']})(?![a-z0-9])"
    for que, campos in _CAMPOS.items():
        m = re.match(rf"^(?:{_TODO}\s*(?:the\s+)?)?{_ART}*(?:{_QUE[que]})(?P<r>\W.*|)$", o)
        if not m:
            continue
        r = m["r"].strip()
        if not r or re.fullmatch(rf"{_ART}*{_TODO}?\s*{_ART}*(?:{_CONTENIDO})?", r):
            quien = None if _plural(que, o) or _todo(r or "x") else act
            if quien is None and not _plural(que, o):
                con = [i for i, s in enumerate(sl, 1) if any(s.get(k) for k in campos)]
                if len(con) != 1:
                    return None
                quien = con[0]
            ns = [quien] if quien else list(range(1, len(sl) + 1))
        elif re.search(diapo, r) and re.search(rf"\b(?:{_TODO}|cada|each)\b", r):
            ns = list(range(1, len(sl) + 1))
        elif re.search(diapo, r) and _solo_numeros(re.sub(diapo, " ", r)):
            ns = _numeros(r, len(sl)) or ([act] if act else [])
        elif _es("portada", r):
            ns = [1]
        else:
            return None
        tocan = [n for n in ns if any(sl[n - 1].get(k) for k in campos)]
        if not ns:
            return None
        if not tocan:
            raise GenError("not_there")
        for n in tocan:
            out["slides"][n - 1] = clear_slide(sl[n - 1], campos)
        return _hecho(out, len(tocan), "slides")
    ns: list[int] = []
    if _es("portada", o):
        ns = [1]
    elif re.search(diapo, o):
        resto = re.sub(diapo, " ", o)
        if _solo_numeros(resto):
            ns = _numeros(o, len(sl)) or ([act] if act and not _plural("diapo", o) else [])
        elif re.search(r"\b(?:vacias?|en blanco|empty|blank|buides?|leere[n]?|vides?)\b", resto):
            ns = [i for i, s in enumerate(sl, 1) if not any(v for k, v in s.items() if k not in ("layout", "id", "title")) and s.get("title", "") in ("", "·")]
            if not ns:
                raise GenError("not_there")
        elif (k := _unico([(i, s.get("title", "")) for i, s in enumerate(sl, 1)], _nombre(o, "diapo"))) is not None:
            ns = [k]
    if not ns:
        return None
    if len(ns) >= len(sl):
        out["slides"] = [{"layout": "title", "title": ""}]
    else:
        out["slides"] = [s for i, s in enumerate(out["slides"], 1) if i not in ns]
    return _hecho(out, len(ns), "slides")


# ── hojas ──
def drop_column(content: dict, si: int, col: int) -> dict:
    """Quita una columna (base 0) y recoloca fórmulas, formatos, filtro y gráficos. La fórmula que la miraba sola queda como error visible, igual que en Excel."""
    from app.artifacts import sheet_engine as E
    from app.environments.sheets_engine import box
    c = copy.deepcopy(content)
    nombre = E.sheets_of(c)[si]["name"]
    hojas = c["sheets"] if E.is_v2(c) else [c]
    h = hojas[si]
    if h["columns"] <= 1:
        h["rows"] = [[""] for _ in h["rows"]]
        return c
    ref = re.compile(r"((?:'[^']+'|[A-Za-z_]\w*)!)?(\$?)([A-Z])(\$?)(\d{1,4})(?::(\$?)([A-Z])(\$?)(\d{1,4}))?(?![\w(])")

    def mover(f: str, propia: bool) -> str:
        def uno(m):
            hoja = (m[1] or "")[:-1].strip("'")
            if (hoja and hoja != nombre) or (not hoja and not propia):
                return m[0]
            a, b = ord(m[3]) - 65, ord(m[7]) - 65 if m[7] else None
            if b is None:
                return "#REF!" if a == col else f"{m[1] or ''}{m[2]}{chr(65 + a - (a > col))}{m[4]}{m[5]}"
            a2, b2 = a - (a > col), b - (b >= col)
            return "#REF!" if b2 < a2 else f"{m[1] or ''}{m[2]}{chr(65 + a2)}{m[4]}{m[5]}:{m[6]}{chr(65 + b2)}{m[8]}{m[9]}"
        return "".join(p if i % 2 else ref.sub(uno, p) for i, p in enumerate(re.split(r'("[^"]*")', f)))

    def rango(r: str) -> str | None:
        r1, c1, r2, c2 = E.parse_range(r)
        c1, c2 = c1 - (c1 > col), c2 - (c2 >= col)
        return None if c2 < c1 else E.col_name(c1) + (":" + E.col_name(c2) if re.fullmatch(r"[A-Za-z]:[A-Za-z]", r) else f"{r1 + 1}" + (f":{E.col_name(c2)}{r2 + 1}" if ":" in r else ""))
    h["rows"] = [[x for j, x in enumerate(f) if j != col] for f in h["rows"]]
    h["columns"] -= 1
    if h.get("cols"):
        h["cols"] = [x for j, x in enumerate(h["cols"]) if j != col]
    if h.get("cf"):
        h["cf"] = [{**r, "range": n} for r in h["cf"] if (n := rango(str(r["range"]).replace("$", "")))]
    if h.get("filter"):
        n = rango(h["filter"])
        h.pop("filter") if n is None else h.update(filter=n)
    if h.get("charts"):
        h["charts"] = [{**g, "range": n} for g in h["charts"] if (n := rango(g["range"])) and box(n)[3] > box(n)[1]]
    if (f := h.get("freeze")) and f.get("cols", 0) > col:
        h["freeze"] = {**f, "cols": f["cols"] - 1}
    for sj, s in enumerate(hojas):
        s["rows"] = [[mover(x, sj == si) if isinstance(x, str) and x.startswith("=") else x for x in f] for f in s["rows"]]
    return c


def _sheet(o: str, c: dict, ref: dict | None) -> Built | None:
    from app.artifacts import sheet_engine as E
    from app.artifacts.gen.grid import _quitar_fila
    out = copy.deepcopy(c)
    v2 = E.is_v2(c)
    si = c.get("active", 0) if v2 else 0
    hojas = out["sheets"] if v2 else [out]
    h = hojas[si]
    filas = h["rows"]
    usadas = max((i for i, f in enumerate(filas, 1) if any(x not in (None, "") for x in f)), default=0)

    def vacia(r1, c1, r2, c2) -> Built:
        n = 0
        for f in filas[r1:r2 + 1]:
            for j in range(c1, min(c2 + 1, len(f))):
                n += f[j] not in (None, "")
                f[j] = ""
        if not n:
            raise GenError("not_there")
        return _hecho(out, n, "cells")
    if _ESTO.match(o) or (_es("celda", o) and ref):
        if not ref or ref.get("kind") != "range":
            return None
        if v2 and ref.get("sheet"):
            h = next(s for s in hojas if s["name"] == ref["sheet"])
            filas = h["rows"]
        r1, c1, r2, c2 = E.parse_range(ref["range"])
        return vacia(r1, c1, r2, c2)
    if _todo(o):
        r = vacia(0, 0, len(filas) - 1, 25)
        for k in ("cf", "filter", "charts", "freeze", "cols"):
            h.pop(k, None)
        return r
    if (m := re.fullmatch(rf"{_ART}*(?:(?:{_QUE['celda']}|contenido|content)\s+)?{_ART}*([a-z])(\d{{1,3}})(?:\s*(?::|a|to)\s*([a-z])(\d{{1,3}}))?", o)):
        c1, r1, c2, r2 = ord(m[1]) - 97, int(m[2]) - 1, ord(m[3] or m[1]) - 97, int(m[4] or m[2]) - 1
        return vacia(min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2))
    for que, claves in (("grafico", ("charts",)), ("filtro", ("filter",)), ("formato", ("cf",))):
        if _es(que, o):
            hay = [k for k in claves if h.get(k)]
            if not hay:
                raise GenError("not_there")
            n = len(h[hay[0]]) if isinstance(h[hay[0]], list) else 1
            if n > 1 and que == "grafico" and not _plural(que, o):
                return None
            for k in hay:
                del h[k]
            return _hecho(out, n, "cells")
    if re.search(rf"(?<![a-z0-9])(?:{_QUE['columna']})(?![a-z0-9])", o):
        resto = re.sub(rf"(?<![a-z0-9])(?:{_QUE['columna']})(?![a-z0-9])", " ", o)
        cols = [ord(x) - 97 for x in re.findall(r"(?<!\w)([b-df-hj-xz]|[aeiy]$)(?!\w)", resto.strip())]      # «b y c»: la «y» no es una columna
        otras = [w for w in re.findall(r"[^\W\d_]+", resto) if len(w) > 1 and w not in _ORD and w not in ("la", "el", "las", "los", "the", "les", "del", "de", "and", "und", "et", "die")]
        if otras or not cols:
            cab = max(0, h.get("header_rows", 1) - 1)
            nombre = _nombre(o, "columna") or re.sub(rf"^{_ART}+", "", re.sub(rf"\s*(?:{_QUE['columna']})$", "", o))
            k = _unico([(j, str(x)) for j, x in enumerate(filas[cab] if cab < len(filas) else []) if x not in (None, "")], nombre)
            if k is None and not otras:
                n_usadas = max((j for f in filas for j, x in enumerate(f, 1) if x not in (None, "")), default=0)
                cols = [n - 1 for n in _numeros(resto, n_usadas)]
            else:
                cols = [k] if k is not None else []
        cols = [x for x in cols if x < h["columns"]]
        if not cols:
            return None
        nuevo = c
        for k in sorted(set(cols), reverse=True):
            nuevo = drop_column(nuevo, si, k)
        return _hecho(nuevo, len(set(cols)), "columns")
    if re.search(rf"(?<![a-z0-9])(?:{_QUE['fila']})(?![a-z0-9])", o):
        resto = re.sub(rf"(?<![a-z0-9])(?:{_QUE['fila']})(?![a-z0-9])", " ", o)
        if re.search(r"\b(?:vacias?|en blanco|empty|blank|buides|leere[n]?|vides?)\b", resto):
            ns = [i for i, f in enumerate(filas[:usadas], 1) if all(x in (None, "") for x in f)]
            if not ns:
                raise GenError("not_there")
        elif _solo_numeros(resto):
            ns = _numeros(o, max(usadas, 1))
        else:
            k = _unico([(i, str(f[0])) for i, f in enumerate(filas, 1) if f and f[0] not in (None, "")], _nombre(o, "fila"))
            ns = [k] if k else []
        if not ns:
            return None
        nuevo = c
        for n in sorted(ns, reverse=True):
            nuevo = _quitar_fila(nuevo, si, n)
        return _hecho(nuevo, len(ns), "rows")
    if re.search(rf"(?<![a-z0-9])(?:{_QUE['pestana']})(?![a-z0-9])", o) and v2 and len(hojas) > 1:
        k = _unico([(i, s["name"]) for i, s in enumerate(hojas)], _nombre(o, "pestana"))
        if k is None and re.fullmatch(rf"(?:est[ea]|this|aquesta|diese[sn]?|cette?)\s+(?:{_QUE['pestana']})", o):
            k = si
        if k is None:
            return None
        nombre = hojas[k]["name"]
        usan = [s["name"] for i, s in enumerate(hojas) if i != k and any(isinstance(x, str) and x.startswith("=") and re.search(rf"(?:'{re.escape(nombre)}'|(?<!\w){re.escape(nombre)})!", x, re.I) for f in s["rows"] for x in f)]
        if usan:
            raise GenError("in_use", ", ".join(usan))
        del hojas[k]
        out["active"] = min(si - (k < si), len(hojas) - 1)
        return _hecho(out, 1, "tabs")
    return None


# ── diseño ──
def _design(o: str, c: dict, ref: dict | None) -> Built | None:
    from app.artifacts.kinds import design_layers as dl
    out = copy.deepcopy(c)
    bs = out["artboards"]
    if re.search(rf"(?<![a-z0-9])(?:{_QUE['lienzo']})(?![a-z0-9])", o) and not _todo(o):
        resto = re.sub(rf"(?<![a-z0-9])(?:{_QUE['lienzo']})(?![a-z0-9])", " ", o)
        ns = _numeros(o, len(bs)) if _solo_numeros(resto) else []
        if not ns and (k := _unico([(i, b.get("name", "")) for i, b in enumerate(bs, 1)], _nombre(o, "lienzo"))):
            ns = [k]
        if not ns or len(ns) >= len(bs):
            return None
        out["artboards"] = [b for i, b in enumerate(bs, 1) if i not in ns]
        return _hecho(out, len(ns), "boards")
    con = [b for b in bs if b.get("layers")]
    if not con:
        return None
    if _todo(o):
        quita = lambda ly: True                                                # noqa: E731
    elif _es("fondo", o):
        for b in con:
            b["background"] = "#ffffff"
            b["source"] = dl.svg_from_board(b)
        return _hecho(out, len(con), "boards") if out != c else None
    elif _es("titulo", o) or _es("subtitulo", o):
        pat = _QUE["subtitulo" if _es("subtitulo", o) else "titulo"]
        quita = lambda ly: ly["type"] == "text" and re.fullmatch(pat, norm(ly.get("name")))      # noqa: E731
        if not any(quita(ly) for b in con for ly in b["layers"]) and _es("titulo", o):           # sin nombre: el título es el texto más grande
            mayores = {id(max((ly for ly in b["layers"] if ly["type"] == "text"), key=lambda ly: ly.get("fontSize", 0), default=None)) for b in con}
            quita = lambda ly: id(ly) in mayores                               # noqa: E731
    else:
        tipo = next((t for que, t in (("texto", ("text",)), ("imagen", ("image",)), ("forma", ("rect", "ellipse", "path")), ("linea", ("line",))) if _es(que, o) and _plural(que, o)), None)
        if tipo:
            quita = lambda ly: ly["type"] in tipo                              # noqa: E731
        else:
            nombre = re.sub(rf"^{_ART}+(?:(?:{_QUE['texto']})\s+)?", "", o).strip(" \"'«»“”")
            todas = [(id(ly), t) for b in con for ly in b["layers"] for t in {ly.get("text", ""), ly.get("name", "")} if t]
            hay = {i for i, t in todas if norm(t) == nombre} if nombre else set()
            if len(hay) != 1:
                return None
            quita = lambda ly: id(ly) in hay                                   # noqa: E731
    n = 0
    for b in con:
        antes = len(b["layers"])
        b["layers"] = [ly for ly in b["layers"] if not quita(ly)]
        if len(b["layers"]) != antes:
            n += antes - len(b["layers"])
            b["source"] = dl.svg_from_board(b)
    if not n:
        raise GenError("not_there")
    return _hecho(out, n, "layers")


# ── pizarra ──
def _board(o: str, c: dict, ref: dict | None) -> Built | None:
    out = copy.deepcopy(c)
    ns, es, gs = out["nodes"], out.get("edges", []), out.get("groups", [])

    def fuera(ids: set) -> Built:
        out["nodes"] = [n for n in ns if n["id"] not in ids]
        out["edges"] = [e for e in es if e["from"] not in ids and e["to"] not in ids]
        vivos = {n.get("group") for n in out["nodes"]}
        tenian = {n.get("group") for n in ns}
        out["groups"] = [g for g in gs if g.get("id") in vivos or g.get("id") not in tenian]
        return _hecho(out, len(ids), "notes")
    if _todo(o) or (re.fullmatch(rf"{_TODO}\s*{_ART}*(?:{_QUE['notas']}|{_QUE['widget']})", o)):
        if not ns:
            raise GenError("not_there")
        r = fuera({n["id"] for n in ns})
        out["groups"] = []
        return r
    if _es("conexion", o):
        if not es:
            raise GenError("not_there")
        out["edges"] = []
        return _hecho(out, len(es), "notes")
    if _es("grupo", o) and _plural("grupo", o):                                # los marcos; las notas se quedan
        if not gs:
            raise GenError("not_there")
        out["groups"], out["nodes"] = [], [{k: v for k, v in n.items() if k != "group"} for n in ns]
        return _hecho(out, len(gs), "notes")
    if re.match(rf"^{_ART}*(?:{_QUE['grupo']})\s", o):
        g = _unico([(i, str(g.get("label", ""))) for i, g in enumerate(gs)], _nombre(o, "grupo"))
        if g is None:
            return None
        ids = {n["id"] for n in ns if n.get("group") == gs[g]["id"]}
        r = fuera(ids)
        out["groups"] = [x for x in out["groups"] if x.get("id") != gs[g]["id"]]
        r.counts = {"notes": max(1, len(ids)), "removed": max(1, len(ids))}
        return r
    nombre = _nombre(o, "notas") or re.sub(rf"^{_ART}+", "", o).strip(" \"'«»“”")
    hay = [n["id"] for n in ns if norm(n.get("text")) == nombre]
    return fuera(set(hay)) if len(hay) == 1 else None


# ── panel de datos ──
def _data(o: str, c: dict, ref: dict | None) -> Built | None:
    out = copy.deepcopy(c)
    ws = out.get("widgets") or []
    tipos = {"stat": _QUE["cifra"], "table": _QUE["tabla"], "pie": r"tartas?|quesos?|sectores|pie(?: charts?)?|donuts?|饼图", "line": r"graficos? de lineas?|line charts?|折线图", "bar": r"graficos? de barras?|bar charts?|柱状图"}
    if _todo(o):
        fuera = set(range(len(ws)))
    elif (m := re.fullmatch(rf"(?:{_TODO}\s*(?:the\s+)?)?{_ART}*(?:{_QUE['titulo']})(?:\s+{_ART}*(?:{_QUE['widget']}|{_QUE['grafico']}))?", o)) and _plural("titulo", o):
        n = sum(bool(w.get("title")) for w in ws)
        for w in ws:
            w["title"] = ""
        return _hecho(out, n, "widgets") if n else None
    elif re.search(rf"(?<![a-z0-9])(?:{_QUE['widget']})(?![a-z0-9])", o) and _solo_numeros(re.sub(rf"(?<![a-z0-9])(?:{_QUE['widget']})(?![a-z0-9])", " ", o)):
        fuera = {n - 1 for n in _numeros(o, len(ws))}
    elif (k := next((k for k, p in tipos.items() if re.fullmatch(rf"(?:{_TODO}\s*(?:the\s+)?)?{_ART}*(?:{p})", o)), None)) or _es("grafico", o):
        fuera = {i for i, w in enumerate(ws) if (w["kind"] == k if k else w["kind"] in ("bar", "line", "pie"))}
        if not fuera:
            raise GenError("not_there")
        if len(fuera) > 1 and not (_plural("grafico", o) or _plural("cifra", o) or _plural("tabla", o)):
            return None
    else:
        u = _unico([(i, w.get("title", "")) for i, w in enumerate(ws)], _nombre(o, "grafico") or _nombre(o, "cifra") or _nombre(o, "tabla") or _nombre(o, "widget") or re.sub(rf"^{_ART}+", "", o))
        fuera = {u} if u is not None else set()
    if not fuera:
        return None
    out["widgets"] = [w for i, w in enumerate(ws) if i not in fuera]
    return _hecho(out, len(fuera), "widgets")


def _page(o: str, c: dict, ref: dict | None) -> Built | None:
    return None                                                                # el código que use el elemento también cambia: lo ajusta el modelo


_TIPOS = {"docs": _docs, "slides": _slides, "sheet": _sheet, "design": _design, "whiteboard": _board, "data": _data, "page": _page}


def resolve(kind: str, ask: str, content: dict, ref: dict | None = None) -> Built | None:
    """Contenido ya sin lo pedido, o None si lo tiene que resolver el modelo. `GenError("not_there")` si eso no está: no se finge haberlo borrado."""
    o = _objeto(ask)
    if not o:
        return None
    r = _TIPOS[kind](o, content, ref)
    return None if r is None or r.content == content else r


def weight(content) -> int:
    """Cuánto contenido hay: para comprobar que tras un borrado del modelo queda menos."""
    if isinstance(content, dict):
        return sum(1 + weight(v) for k, v in content.items() if k not in ("source", "id", "layout", "theme") and v not in (None, "", [], {}, False))
    if isinstance(content, list):
        return sum(1 + weight(v) for v in content if v not in (None, ""))
    return len(content) if isinstance(content, str) else 1
