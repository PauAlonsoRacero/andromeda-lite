"""eval/std/ifeval.py — verificadores DETERMINISTAS de IFEval (Zhou et al., 2023), réplica de `instructions.py` de
google-research/instruction_following_eval sin dependencias (nltk, langdetect).

Métricas oficiales: prompt-level strict/loose e instruction-level strict/loose. «loose» = la respuesta cumple en ALGUNA de sus
8 variantes (original, sin «*», sin primera línea, sin última, sin ambas, y combinaciones), igual que el original.

Diferencias conocidas (se cuentan en `aproximadas` por resultado):
· `length_constraints:number_sentences` — el original usa el segmentador punkt de nltk; aquí una regex de fin de frase.
· `language:response_language` y la parte «está en inglés» de `change_case:english_*` — el original usa langdetect; aquí un
  detector pequeño por escritura Unicode + palabras vacías. Con pocas palabras puede fallar.
Todo lo demás (contar palabras con \\w+, viñetas, secciones, JSON, títulos <<…>>, posdata, marcadores [ ], etc.) es la misma regla.
"""
from __future__ import annotations

import json
import re

APROXIMADAS = {"length_constraints:number_sentences", "language:response_language", "change_case:english_capital",
               "change_case:english_lowercase"}


def _cmp(valor: int, n: int, rel: str) -> bool:
    if rel == "less than":
        return valor < n
    if rel == "at least":
        return valor >= n
    raise ValueError(f"relación desconocida: {rel}")


def _palabras(t: str) -> list[str]:
    return re.findall(r"\w+", t)


def _frases(t: str) -> int:
    partes = [p for p in re.split(r"(?<=[.!?])\s+|\n+", t.strip()) if re.search(r"\w", p)]
    return len(partes)


_VACIAS = {
    "en": "the and is are of to in that it you for with this was be on not have as",
    "es": "el la los las de que y en un una es por con para no se lo del",
    "fr": "le la les des et est un une que pour dans pas ce qui sur avec",
    "de": "der die das und ist nicht ein eine zu mit den von sich auch auf",
    "it": "il la di che e un una per non sono con del della gli le",
    "pt": "o a os as de que e um uma para com não do da em se",
}
_ESCRITURAS = {"ru": r"[Ѐ-ӿ]", "ar": r"[؀-ۿ]", "hi": r"[ऀ-ॿ]", "zh-cn": r"[一-鿿]",
               "ja": r"[぀-ヿ]", "ko": r"[가-힯]", "th": r"[฀-๿]", "bn": r"[ঀ-৿]",
               "te": r"[ఀ-౿]", "kn": r"[ಀ-೿]", "ta": r"[஀-௿]", "gu": r"[઀-૿]",
               "mr": r"[ऀ-ॿ]", "ne": r"[ऀ-ॿ]", "pa": r"[਀-੿]", "fa": r"[؀-ۿ]",
               "ur": r"[؀-ۿ]", "el": r"[Ͱ-Ͽ]", "he": r"[֐-׿]", "bg": r"[Ѐ-ӿ]",
               "uk": r"[Ѐ-ӿ]"}


def idioma_probable(t: str, esperado: str) -> bool:
    """¿Parece `esperado` (código langdetect)? Aproximación: escritura Unicode o mayoría de palabras vacías."""
    letras = [c for c in t if c.isalpha()]
    if not letras:
        return False
    if esperado in _ESCRITURAS:
        return sum(bool(re.match(_ESCRITURAS[esperado], c)) for c in letras) / len(letras) > 0.5
    ws = [w.lower() for w in _palabras(t)]
    if esperado not in _VACIAS:
        return sum(c.isascii() for c in letras) / len(letras) > 0.8      # latín sin lista: solo se exige escritura latina
    cuentas = {k: sum(w in set(v.split()) for w in ws) for k, v in _VACIAS.items()}
    return cuentas[esperado] > 0 and cuentas[esperado] == max(cuentas.values())


def comprobar(iid: str, kw: dict, r: str, prompt: str = "") -> bool:
    kw = {k: v for k, v in (kw or {}).items() if v is not None}
    t = r or ""
    if iid == "keywords:existence":
        return all(re.search(re.escape(k), t, re.I) for k in kw["keywords"])
    if iid == "keywords:frequency":
        return _cmp(len(re.findall(re.escape(kw["keyword"]), t, re.I)), int(kw["frequency"]), kw["relation"])
    if iid == "keywords:forbidden_words":
        return not any(re.search(r"\b" + re.escape(w) + r"\b", t, re.I) for w in kw["forbidden_words"])
    if iid == "keywords:letter_frequency":
        return _cmp(t.lower().count(kw["letter"].lower()), int(kw["let_frequency"]), kw["let_relation"])
    if iid == "language:response_language":
        return idioma_probable(t, kw["language"])
    if iid == "length_constraints:number_sentences":
        return _cmp(_frases(t), int(kw["num_sentences"]), kw["relation"])
    if iid == "length_constraints:number_paragraphs":
        ps = re.split(r"\s?\*\*\*\s?", t)
        n = len(ps)
        for i, p in enumerate(ps):
            if not p.strip():
                if i == 0 or i == len(ps) - 1:
                    n -= 1
                else:
                    return False
        return n == int(kw["num_paragraphs"])
    if iid == "length_constraints:number_words":
        return _cmp(len(_palabras(t)), int(kw["num_words"]), kw["relation"])
    if iid == "length_constraints:nth_paragraph_first_word":
        ps = re.split(r"\n\n", t)
        n = len(ps)
        for p in ps:
            if not p.strip():
                n -= 1
        k = int(kw["nth_paragraph"])
        if k > n:
            return False
        p = [x for x in ps if x.strip()][k - 1].strip()
        primera = ""
        for w in p.split():
            primera = w.lstrip("'\"").rstrip(".,!?\"'").lower()
            break
        return n == int(kw["num_paragraphs"]) and primera == str(kw["first_word"]).lower()
    if iid == "detectable_content:number_placeholders":
        return len(re.findall(r"\[.*?\]", t)) >= int(kw["num_placeholders"])
    if iid == "detectable_content:postscript":
        m = kw["postscript_marker"].strip().lower()
        pat = r"\s*p\.\s?p\.?\s?s.*$" if m == "p.p.s" else (r"\s*p\.\s?s\..*$" if m == "p.s." else r"\s*" + re.escape(m) + r".*$")
        return bool(re.findall(pat, t.lower(), flags=re.MULTILINE))
    if iid == "detectable_format:number_bullet_lists":
        n = len(re.findall(r"^\s*\*[^\*].*$", t, flags=re.MULTILINE)) + len(re.findall(r"^\s*-.*$", t, flags=re.MULTILINE))
        return n == int(kw["num_bullets"])
    if iid == "detectable_format:constrained_response":
        return any(o in t.strip() for o in ("My answer is yes.", "My answer is no.", "My answer is maybe."))
    if iid == "detectable_format:number_highlighted_sections":
        n = sum(1 for h in re.findall(r"\*[^\n\*]*\*", t) if h.strip("*").strip())
        n += sum(1 for h in re.findall(r"\*\*[^\n\*]*\*\*", t) if h.removeprefix("**").removesuffix("**").strip())
        return n >= int(kw["num_highlights"])
    if iid == "detectable_format:multiple_sections":
        secs = re.split(r"\s?" + re.escape(kw["section_spliter"]) + r"\s?\d+\s?", t)
        return len(secs) - 1 >= int(kw["num_sections"])
    if iid == "detectable_format:json_format":
        v = t.strip().removeprefix("```json").removeprefix("```Json").removeprefix("```JSON").removeprefix("```")
        v = v.removesuffix("```").strip()
        try:
            json.loads(v)
            return True
        except ValueError:
            return False
    if iid == "detectable_format:title":
        return any(x.lstrip("<").rstrip(">").strip() for x in re.findall(r"<<[^\n]+>>", t))
    if iid == "combination:two_responses":
        rs = t.split("******")
        vals = [x.strip() for x in rs if x.strip()]
        valid = all(x.strip() or i in (0, len(rs) - 1) for i, x in enumerate(rs))
        return valid and len(vals) == 2 and vals[0] != vals[1]
    if iid == "combination:repeat_prompt":
        return t.strip().lower().startswith(kw["prompt_to_repeat"].strip().lower())
    if iid == "startend:end_checker":
        return t.strip().strip('"').lower().endswith(kw["end_phrase"].strip().lower())
    if iid == "change_case:capital_word_frequency":
        return _cmp(sum(1 for w in _palabras(t) if w.isupper()), int(kw["capital_frequency"]), kw["capital_relation"])
    if iid == "change_case:english_capital":
        return t.isupper() and idioma_probable(t, "en")
    if iid == "change_case:english_lowercase":
        return t.islower() and idioma_probable(t, "en")
    if iid == "punctuation:no_comma":
        return "," not in t
    if iid == "startend:quotation":
        s = t.strip()
        return len(s) > 1 and s[0] == '"' and s[-1] == '"'
    raise KeyError(iid)


def variantes_loose(r: str) -> list[str]:
    lineas = r.split("\n")
    sin1, sinU, sin2 = "\n".join(lineas[1:]).strip(), "\n".join(lineas[:-1]).strip(), "\n".join(lineas[1:-1]).strip()
    rev = r.replace("*", "")
    return [r, rev, sin1, sinU, sin2, sin1.replace("*", ""), sinU.replace("*", ""), sin2.replace("*", "")]


def puntuar(item: dict, respuesta: str) -> dict:
    """item: {"key"|"id", "prompt", "instruction_id_list", "kwargs"} (formato oficial)."""
    ids, kws = item["instruction_id_list"], item.get("kwargs") or [{}] * len(item["instruction_id_list"])
    estricto, laxo, desconocidas = [], [], []
    variantes = variantes_loose(respuesta or "")
    for iid, kw in zip(ids, kws, strict=False):
        try:
            estricto.append(bool((respuesta or "").strip()) and comprobar(iid, kw, respuesta, item.get("prompt", "")))
            laxo.append(any(v.strip() and comprobar(iid, kw, v, item.get("prompt", "")) for v in variantes))
        except KeyError:
            desconocidas.append(iid)
            estricto.append(False)
            laxo.append(False)
    return {"prompt_strict": all(estricto), "prompt_loose": all(laxo), "inst_strict": estricto, "inst_loose": laxo,
            "aproximadas": sum(1 for i in ids if i in APROXIMADAS), "desconocidas": desconocidas}
