"""asset_kit.py — iconos propios (trazos sobre una caja de 1000 × 1000, sin fuentes, red ni dependencias) y cómo se eligen.

`pick(texto)` busca el icono de un concepto en seis idiomas y devuelve None si no hay uno que lo represente: mejor sin icono que con uno
cualquiera. `svg` y `png` lo sacan suelto, teñido con el color que se pida (el de la marca, por ejemplo)."""
from __future__ import annotations

import math
import re
import unicodedata


def _arc(cx: float, cy: float, r: float, a: float = 0, b: float = 360, n: int = 24) -> list[float]:
    out: list[float] = []
    for i in range(n + 1):
        t = math.radians(a + (b - a) * i / n)
        out += [round(cx + r * math.cos(t), 1), round(cy + r * math.sin(t), 1)]
    return out


def _box(x0: float, y0: float, x1: float, y1: float) -> list[float]:
    return [x0, y0, x1, y0, x1, y1, x0, y1, x0, y0]


def _gear() -> list[float]:
    out: list[float] = []
    for i in range(8):
        for d, r in ((-15, 300), (-10, 410), (10, 410), (15, 300)):
            t = math.radians(i * 45 + d)
            out += [round(500 + r * math.cos(t), 1), round(500 + r * math.sin(t), 1)]
    return out + out[:2]


ICONS: dict[str, list[list[float]]] = {
    "target": [_arc(500, 500, 400), _arc(500, 500, 230), _arc(500, 500, 60, n=12)],
    "rocket": [[500, 80, 640, 230, 680, 430, 660, 660, 340, 660, 320, 430, 360, 230, 500, 80], _arc(500, 380, 75, n=16), [330, 500, 200, 640, 200, 800, 350, 700], [670, 500, 800, 640, 800, 800, 650, 700], [440, 740, 500, 910, 560, 740]],
    "idea": [[*_arc(500, 400, 280, 130, 410), 600, 720, 400, 720, *_arc(500, 400, 280, 130, 131, 1)], [410, 810, 590, 810], [450, 900, 550, 900]],
    "heart": [[500, 850, 160, 500, *_arc(325, 350, 200, 160, 330, 12), 500, 320, *_arc(675, 350, 200, 210, 380, 12), 500, 850]],
    "leaf": [[180, 820, 200, 480, 340, 260, 560, 160, 840, 150, 850, 420, 760, 640, 560, 780, 320, 800, 180, 820], [180, 820, 420, 560, 640, 360]],
    "gear": [_gear(), _arc(500, 500, 140)],
    "lock": [_box(210, 440, 790, 890), [320, 440, 320, 320, *_arc(500, 300, 180, 180, 360, 14), 680, 440], [500, 610, 500, 720]],
    "money": [_arc(500, 500, 400), [630, 370, 560, 310, 450, 310, 380, 370, 400, 450, 500, 490, 600, 530, 630, 620, 560, 690, 440, 690, 370, 630], [500, 230, 500, 770]],
    "cart": [[90, 170, 220, 170, 330, 640, 770, 640, 870, 290, 250, 290], _arc(400, 790, 60, n=14), _arc(700, 790, 60, n=14)],
    "truck": [[90, 250, 590, 250, 590, 700, 90, 700, 90, 250], [590, 400, 770, 400, 910, 550, 910, 700, 590, 700], _arc(280, 740, 85, n=16), _arc(740, 740, 85, n=16)],
    "book": [[500, 240, 380, 170, 120, 170, 120, 790, 380, 790, 500, 860, 620, 790, 880, 790, 880, 170, 620, 170, 500, 240], [500, 240, 500, 860]],
    "users": [_arc(370, 330, 150), _arc(370, 850, 290, 185, 355), _arc(690, 370, 115, 230, 450), [720, 590, 830, 630, 910, 720, 930, 840]],
    "flag": [[200, 910, 200, 110], [200, 150, 800, 150, 680, 350, 800, 550, 200, 550]],
    "cloud": [[270, 760, *_arc(290, 580, 180, 100, 260, 10), *_arc(490, 420, 210, 195, 330, 12), *_arc(740, 590, 170, 285, 450, 10), 270, 760]],
    "sun": [_arc(500, 500, 190), *[[round(500 + 280 * math.cos(math.radians(k)), 1), round(500 + 280 * math.sin(math.radians(k)), 1), round(500 + 400 * math.cos(math.radians(k)), 1), round(500 + 400 * math.sin(math.radians(k)), 1)] for k in range(0, 360, 45)]],
    "drop": [[500, 90, *_arc(500, 610, 290, -40, 220, 20), 500, 90]],
    "code": [[330, 260, 90, 500, 330, 740], [670, 260, 910, 500, 670, 740], [580, 180, 420, 820]],
    "database": [[160, 220, 260, 140, 500, 110, 740, 140, 840, 220, 740, 300, 500, 330, 260, 300, 160, 220], [160, 220, 160, 780, 260, 860, 500, 890, 740, 860, 840, 780, 840, 220], [160, 500, 260, 580, 500, 610, 740, 580, 840, 500]],
    "search": [_arc(430, 430, 300), [650, 650, 890, 890]],
    "camera": [[100, 280, 300, 280, 380, 160, 620, 160, 700, 280, 900, 280, 900, 820, 100, 820, 100, 280], _arc(500, 530, 170)],
    "music": [_arc(270, 760, 120, n=16), _arc(730, 680, 120, n=16), [390, 760, 390, 220, 850, 130, 850, 680]],
    "home": [[90, 500, 500, 130, 910, 500], [210, 400, 210, 870, 790, 870, 790, 400], [420, 870, 420, 610, 580, 610, 580, 870]],
    "building": [_box(220, 100, 780, 900), [380, 260, 440, 260], [560, 260, 620, 260], [380, 430, 440, 430], [560, 430, 620, 430], [380, 600, 440, 600], [560, 600, 620, 600], [430, 900, 430, 760, 570, 760, 570, 900]],
    "plane": [[90, 480, 910, 110, 640, 890, 460, 590, 90, 480], [460, 590, 910, 110]],
    "food": [[250, 100, 250, 900], [130, 100, 130, 330, 250, 430, 370, 330, 370, 100], [720, 900, 720, 100, 580, 260, 560, 520, 720, 560]],
    "medal": [_arc(500, 370, 270), [340, 590, 270, 910, 500, 790, 730, 910, 660, 590], [400, 370, 475, 445, 610, 300]],
    "alert": [[500, 110, 910, 840, 90, 840, 500, 110], [500, 380, 500, 600], [500, 710, 500, 725]],
    "link": [[560, 300, 660, 200, 760, 180, 830, 250, 820, 350, 640, 530, 540, 550, 460, 490], [440, 700, 340, 800, 240, 820, 170, 750, 180, 650, 360, 470, 460, 450, 540, 510]],
    "layers": [[500, 110, 900, 320, 500, 530, 100, 320, 500, 110], [100, 500, 500, 710, 900, 500], [100, 680, 500, 890, 900, 680]],
    "refresh": [_arc(500, 500, 350, 200, 340, 14), _arc(500, 500, 350, 20, 160, 14), [840, 200, 830, 385, 650, 360], [160, 800, 170, 615, 350, 640]],
    "chat": [[110, 160, 890, 160, 890, 690, 480, 690, 290, 870, 290, 690, 110, 690, 110, 160], [300, 350, 700, 350], [300, 500, 560, 500]],
    "compass": [_arc(500, 500, 400), [660, 340, 560, 560, 340, 660, 440, 440, 660, 340]],
    "graduation": [[60, 390, 500, 190, 940, 390, 500, 590, 60, 390], [250, 480, 250, 720, 500, 830, 750, 720, 750, 480], [890, 415, 890, 690]],
    "document": [[220, 90, 600, 90, 790, 280, 790, 910, 220, 910, 220, 90], [600, 90, 600, 280, 790, 280], [350, 480, 660, 480], [350, 640, 660, 640]],
    "growth": [[100, 760, 370, 490, 540, 640, 890, 270], [650, 260, 890, 260, 890, 500]],
    "decline": [[100, 270, 370, 540, 540, 390, 890, 760], [650, 770, 890, 770, 890, 530]],
    "scale": [[500, 120, 500, 870], [300, 870, 700, 870], [160, 250, 840, 250], [160, 250, 60, 560, 260, 560, 160, 250], [840, 250, 740, 560, 940, 560, 840, 250]],
    "eye": [[70, 500, 240, 300, 500, 210, 760, 300, 930, 500, 760, 700, 500, 790, 240, 700, 70, 500], _arc(500, 500, 130)],
    "robot": [_box(180, 300, 820, 800), [500, 300, 500, 150], _arc(500, 120, 35, n=10), _arc(360, 510, 45, n=12), _arc(640, 510, 45, n=12), [380, 680, 620, 680], [90, 470, 90, 640], [910, 470, 910, 640]],
    "puzzle": [[130, 330, 370, 330, *_arc(460, 260, 90, 140, 400, 12), 560, 330, 780, 330, 780, 540, *_arc(800, 620, 85, 250, 470, 10), 780, 710, 780, 890, 130, 890, 130, 330]],
}

# concepto → raíces de palabra (sin acentos). Solo conceptos claros; «cosa» o «tema» no tienen icono.
_CLAVES: list[tuple[str, str]] = [
    ("alert", r"riesg|risk|risc|peligr|danger|gefahr|alert|warn|advert|amenaz|threat|incid|crisis|风险|警告"), ("shield", r"segur|secur|sicher|protec|proteg|schutz|defens|garant|cumplim|complian|privac|安全|保护"),
    ("lock", r"contrasen|password|cifrad|encript|encrypt|bloque|lock"), ("money", r"diner|cost|preci|price|presupuest|budget|finan|ingres|revenue|ahorr|saving|invers|invest|economi|econom|kosten|geld|preis|umsatz|pagos?\b|pay|impuest|tax|salari|factur|argent|prix|成本|价格|资金|预算|收入"),
    ("growth", r"crec|creix|grow|wachs|croiss|aument|increas|mejor|improv|expan|escal|rendim|performance|tendenc|trend|progres|增长|提升"), ("decline", r"caid|baj[ao]|descen|declin|drop|reduc|decrease|ruckgang|baisse|下降|减少"),
    ("chart", r"dato|data|daten|donnees|metric|kpi|analis|analy|estadis|statist|cifra|result|resultat|indicador|mercad|market|markt|marche|informe|report|数据|分析|市场|结果"),
    ("calendar", r"calendar|fecha|date|plazo|deadline|cronogram|agenda|semana|week|mes\b|month|trimestr|quarter|termin|日期|日历"), ("clock", r"tiemp|time|hora|hour|zeit|temps|duraci|rapid|speed|veloc|puntual|时间|速度"),
    ("target", r"objetiv|objectiu|goal|target|ziel|objectif|meta\b|metas\b|mision|mission|proposit|purpose|foco|focus|enfoque|estrateg|strateg|目标|战略"), ("idea", r"idea|innov|creativ|solucion|solution|losung|propuest|concept|inspir|consej|tip|创新|想法|方案"),
    ("rocket", r"lanz|launch|start|arranq|despeg|startup|llanc|lancement|empez|inicio|begin|启动|发布"), ("users", r"equip|team|persona|people|usuari|user|client|customer|kunde|comunid|communit|socied|social|audien|public|colabor|gente|poblaci|empleado|employee|mitarbeiter|团队|客户|用户|人"),
    ("graduation", r"educ|formaci|aprend|learn|train|curso|course|escuel|school|estudi|student|univers|bildung|schul|lern|培训|教育|学习"), ("book", r"histori|histor|libr|book|lectur|read|cultur|geschicht|buch|livre|guia|guide|manual|历史|书"),
    ("heart", r"salud|health|salut|gesund|sante|bienest|wellb|amor|love|cuidad|care|corazon|satisf|fideli|loyal|健康|关爱"), ("leaf", r"sosten|sustain|nachhalt|durab|medio ambient|environ|umwelt|verd|green|ecolog|natur|planta|plant|clima|climat|carbon|agric|cultiv|recicl|环保|自然|可持续"),
    ("sun", r"solar|sol\b|sun|energi|energy|calor|heat|verano|summer|能源|太阳"), ("bolt", r"electr|potenc|power|strom|impact|fuerza|bateri|batter|电"), ("drop", r"agua|water|aigua|wasser|\beau\b|hidr|hydr|liquid|lluvia|rain|水"),
    ("cloud", r"nube|cloud|nuvol|wolke|nuage|云"), ("database", r"base de dat|database|almacen|storage|speicher|inventar|stock|数据库|存储"), ("code", r"codig|code|softwar|program|desarroll|develop|api\b|entwickl|代码|软件|开发"),
    ("robot", r"inteligencia artificial|artificial intell|\bia\b|\bai\b|\bki\b|robot|automat|machine learning|modelo de lengua|algoritm|人工智能|自动"), ("gear", r"proces|process|prozess|operac|operat|configur|sistem|system|mecan|manten|mainten|tecnic|techn|ingenier|engineer|produc|fabric|流程|系统|技术|生产"),
    ("search", r"investig|research|busq|busc|search|explor|descub|discover|forsch|recherch|diagnos|audit|研究|搜索"), ("eye", r"vision|vista|view|observ|transpar|visibil|monitor|seguimient|透明|愿景"), ("globe", r"mund|world|global|glob|internac|internat|pais|countr|welt|monde|web|internet|online|digital|全球|世界|网络"),
    ("pin", r"lugar|place|ubicac|locat|ciudad|city|ciutat|region|local|barri|mapa|map|ort\b|stadt|ville|destin|地点|城市"), ("plane", r"viaj|travel|viatge|vuelo|flight|reis|voyage|turis|touris|vacac|旅行|旅游"), ("home", r"casa|hogar|home|vivien|hous|haus|maison|teletrab|remot|domest|住房|家"),
    ("building", r"empres|compan|company|negoc|business|corporat|oficin|office|unternehm|entrepris|organiz|institu|banc|bank|公司|企业"), ("cart", r"compr|buy|shop|tiend|store|venta|vend|sale|sell|verkauf|vente|comerci|retail|购物|销售"),
    ("truck", r"logist|envio|entreg|deliver|liefer|livrais|transport|distribu|suministr|supply|物流|运输"), ("food", r"comid|food|aliment|cocin|cook|kitchen|recet|recip|restaur|gastron|nutric|dieta|essen|cuisine|cafe|coffee|\bte\b|食|餐|咖啡|茶"),
    ("music", r"music|sonid|sound|cancion|song|concert|audio|podcast|音乐"), ("camera", r"foto|photo|imagen|image|video|camar|camera|cine|film|照片|影"), ("medal", r"calidad|quality|qualitat|premi|award|logr|achiev|exit|success|erfolg|succes|mejores practic|best pract|certific|excelen|质量|成功"),
    ("scale", r"ley\b|leyes|legal|law|recht|loi|norm|regul|justic|etic|ethic|equilibr|balanc|compar|versus|pros|法律|道德|比较"), ("chat", r"comunic|communic|mensaj|messag|dialog|convers|opinion|feedback|contact|kommunik|沟通|反馈"), ("mail", r"correo|email|mail|newsletter|boletin|邮件"),
    ("phone", r"movil|mobil|phone|telef|app\b|apps\b|手机"), ("link", r"integr|conect|connect|alianz|partner|socio|colabora|relacion|verbind|连接|合作"), ("puzzle", r"compon|module|modul|pieza|complement|plugin|extens|组件"), ("layers", r"capas|layer|nivel|level|estruct|struct|arquitect|architect|层|架构"),
    ("refresh", r"cicl|cycle|iter|renov|renew|actualiz|update|cambio|change|transform|adapt|变化|更新"), ("flag", r"hito|milestone|meilenstein|fita|etapa|phase|fase|bandera|里程碑|阶段"), ("compass", r"rumbo|direcc|direct|guia|orient|valores|values|principi|方向|价值"), ("document", r"document|contrat|contract|polit|policy|requisit|require|archiv|file|文件|合同"),
    ("star", r"clave|key|destac|highlight|important|benefic|benefit|ventaj|advantag|vorteil|avantag|关键|优势"), ("check", r"conclus|resum|summar|cierre|siguientes pasos|next steps|accion|action|recomend|recommend|结论|总结")]


def pick(texto: str, used: set[str] | None = None) -> str | None:
    """El icono del concepto que aparece ANTES en el texto (y que no se haya usado ya), o None."""
    t = "".join(c for c in unicodedata.normalize("NFKD", str(texto or "")) if not unicodedata.combining(c)).casefold()
    hay = []
    for icono, pat in _CLAVES:
        if used and icono in used:
            continue
        m = re.search(rf"(?:(?<![a-z0-9])(?:{pat}))|{'|'.join(p for p in pat.split('|') if not p.isascii()) or '(?!)'}", t)
        if m:
            hay.append((m.start(), icono))
    return min(hay)[1] if hay else None


def svg(name: str, color: str = "#111111", size: int = 64) -> str:
    from app.environments.layers import svg_from_board
    return svg_from_board({"width": size, "height": size, "background": "none", "layers": [{"id": "i", "type": "icon", "icon": name, "x": size * .08, "y": size * .08, "w": size * .84, "h": size * .84, "stroke": color}]})


def png(name: str, color: str = "#111111", size: int = 256) -> bytes:
    from app.environments.layers import render_png
    return render_png({"width": size, "height": size, "background": "none", "layers": [{"id": "i", "type": "icon", "icon": name, "x": size * .08, "y": size * .08, "w": size * .84, "h": size * .84, "stroke": color}]}, 1)
