"""decision_guarantees.py — umbrales con garantía estadística para automatizar decisiones (Adenda 4, DC-04 y DC-06).

Módulo PURO: sin E/S, sin red, sin dependencias nuevas (solo la stdlib) y sin importar nada de D1 (decide/calibration).

Qué hace (y qué NO)
  · DC-04. Dado un conjunto de calibración de pares (confianza, correcta) elige un umbral t tal que la COTA INFERIOR de
    Clopper-Pearson (unilateral, nivel alpha/M con corrección de Bonferroni sobre M ≤ 50 candidatos) del acierto de lo
    automatizado (confianza ≥ t) sea ≥ el objetivo. Si ningún candidato califica -> automatizar=False y se pregunta a la persona.
    Informa AUROC, AURC, ECE y cobertura certificada. El ECE es necesario pero NO suficiente.
  · Garantía exacta: con probabilidad ≥ 1-alpha sobre el muestreo de la calibración, el umbral elegido tiene acierto real
    ≥ objetivo (la rejilla de candidatos depende solo de las confianzas, nunca de las etiquetas). Supone muestras
    intercambiables entre calibración y uso: un cambio de modelo/prompt/etiquetas la invalida (D1 lo marca «sin calibrar»).
  · DC-06. «ninguna/no sé» siempre presente (y NUNCA se automatiza), medición de la fuga fuera de ámbito con cota superior
    de Clopper-Pearson y evaluación de la cascada modelo pequeño -> mayor: solo se activa donde el cómputo medido baja SIN
    bajar la precisión y el umbral certifica algo.
  · Una decisión del modelo NUNCA concede permisos ni sustituye un control determinista: este módulo solo dice si una
    decisión puede saltarse la pregunta a la persona; los controles de permisos siguen siendo de otra capa.
  · Señales de control PROHIBIDAS: autoconsistencia (votos) y confianza verbalizada. Solo se admiten probabilidades de la
    decisión. Toda probabilidad lleva la marca «calibrada» o «sin calibrar».

Contrato con D1: una decisión es {opcion, probabilidades:{etiqueta:p}, calibrada: bool}. Si calibrada es False o no hay umbral
válido, ``decidir`` devuelve automatizar=False.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Sequence

MARCA_CALIBRADA = "calibrada"
MARCA_SIN_CALIBRAR = "sin calibrar"

NINGUNA = "ninguna"                      # opción «ninguna/no sé»: siempre presente, nunca se automatiza
MAX_CANDIDATOS = 50                      # techo de umbrales candidatos (Bonferroni)
SENALES_ADMITIDAS = frozenset({"probabilidad_decision", "probabilidad_calibrada", "margen_decision"})
SENALES_PROHIBIDAS = frozenset({
    "autoconsistencia", "self_consistency", "votos", "voting",
    "verbalizada", "verbalized", "confianza_verbalizada", "verbalized_confidence",
})


# ─────────────────────────────── matemática (stdlib) ───────────────────────────────

def _betacf(a: float, b: float, x: float) -> float:
    """Fracción continua de la beta incompleta (Lentz modificado)."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    d = tiny if abs(d) < tiny else d
    d = 1.0 / d
    h = d
    for m in range(1, 1000):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = tiny if abs(d) < tiny else d
        c = 1.0 + aa / c
        c = tiny if abs(c) < tiny else c
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = tiny if abs(d) < tiny else d
        c = 1.0 + aa / c
        c = tiny if abs(c) < tiny else c
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-16:
            break
    return h


def beta_incompleta_reg(a: float, b: float, x: float) -> float:
    """I_x(a, b), beta incompleta regularizada."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    ln_bt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    bt = math.exp(ln_bt)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def _bisecar(f, objetivo: float, lo: float = 0.0, hi: float = 1.0, it: int = 52) -> float:
    """Raíz de f(x)=objetivo para f creciente en [lo, hi]."""
    for _ in range(it):
        mid = (lo + hi) / 2.0
        if f(mid) < objetivo:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def clopper_pearson_inferior(k: int, n: int, alpha: float) -> float:
    """Cota inferior unilateral exacta de nivel 1-alpha para una proporción binomial (k aciertos de n)."""
    if n <= 0 or k <= 0:
        return 0.0
    if k > n:
        raise ValueError("k > n")
    # p_L: P(X >= k | p_L) = alpha  <=>  I_{p_L}(k, n-k+1) = alpha
    return _bisecar(lambda x: beta_incompleta_reg(k, n - k + 1, x), alpha)


def clopper_pearson_superior(k: int, n: int, alpha: float) -> float:
    """Cota superior unilateral exacta de nivel 1-alpha (k eventos de n)."""
    if n <= 0:
        return 1.0
    if k >= n:
        return 1.0
    if k < 0:
        raise ValueError("k < 0")
    # p_U: P(X <= k | p_U) = alpha  <=>  I_{p_U}(k+1, n-k) = 1-alpha
    return _bisecar(lambda x: beta_incompleta_reg(k + 1, n - k, x), 1.0 - alpha)


def binomial_cola_superior(k: int, n: int, p: float) -> float:
    """P(X >= k) exacta por suma (para verificar la beta incompleta en tests; O(n))."""
    if k <= 0:
        return 1.0
    if p <= 0.0:
        return 0.0
    if p >= 1.0:
        return 1.0
    lp, lq = math.log(p), math.log1p(-p)
    tot = 0.0
    for i in range(k, n + 1):
        tot += math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq)
    return min(1.0, tot)


# ─────────────────────────────── métricas de ranking ───────────────────────────────

Muestra = tuple[float, bool]


def _limpiar(muestras: Iterable[Sequence[Any]]) -> list[Muestra]:
    out: list[Muestra] = []
    for m in muestras:
        c, ok = float(m[0]), bool(m[1])
        if math.isnan(c) or c < 0.0 or c > 1.0:
            raise ValueError(f"confianza fuera de [0,1]: {c!r}")
        out.append((c, ok))
    return out


def auroc(muestras: Sequence[Muestra]) -> float | None:
    """AUROC de la confianza para separar aciertos de errores (empates = 0,5). None si falta una de las dos clases."""
    pos = sum(1 for _, ok in muestras if ok)
    neg = len(muestras) - pos
    if pos == 0 or neg == 0:
        return None
    orden = sorted(muestras, key=lambda m: m[0])
    suma_rangos_pos = 0.0
    i = 0
    n = len(orden)
    while i < n:
        j = i
        while j + 1 < n and orden[j + 1][0] == orden[i][0]:
            j += 1
        rango_medio = (i + j) / 2.0 + 1.0
        suma_rangos_pos += rango_medio * sum(1 for t in range(i, j + 1) if orden[t][1])
        i = j + 1
    u = suma_rangos_pos - pos * (pos + 1) / 2.0
    return u / (pos * neg)


def aurc(muestras: Sequence[Muestra]) -> float | None:
    """Área bajo la curva riesgo-cobertura (menor = mejor). Orden por confianza desc.; un grupo empatado cuenta con el
    riesgo acumulado al cerrar el grupo (no se explota el orden de los empates). Referencia sin ranking = riesgo global."""
    n = len(muestras)
    if n == 0:
        return None
    orden = sorted(muestras, key=lambda m: -m[0])
    errores = 0
    total = 0.0
    i = 0
    while i < n:
        j = i
        while j + 1 < n and orden[j + 1][0] == orden[i][0]:
            j += 1
        errores += sum(1 for t in range(i, j + 1) if not orden[t][1])
        riesgo = errores / (j + 1)
        total += riesgo * (j - i + 1)
        i = j + 1
    return total / n


def ece(muestras: Sequence[Muestra], bins: int = 10) -> float | None:
    """Error de calibración esperado (bins de igual anchura). Necesario pero NO suficiente (puede ser bajo con AUROC ~0,5)."""
    n = len(muestras)
    if n == 0:
        return None
    cubos: list[list[Muestra]] = [[] for _ in range(bins)]
    for c, ok in muestras:
        cubos[min(bins - 1, int(c * bins))].append((c, ok))
    tot = 0.0
    for b in cubos:
        if b:
            conf = sum(c for c, _ in b) / len(b)
            acc = sum(1 for _, ok in b if ok) / len(b)
            tot += len(b) / n * abs(conf - acc)
    return tot


# ─────────────────────────────── umbral con garantía (DC-04) ───────────────────────────────

@dataclass
class Candidato:
    umbral: float
    n: int
    aciertos: int
    cota_inferior: float
    califica: bool
    fuga_cota_superior: float | None = None


@dataclass
class ResultadoUmbral:
    automatizar: bool
    umbral: float | None
    razon: str
    marca: str
    senal: str
    objetivo: float
    alpha: float
    alpha_ajustado: float
    n_calibracion: int
    n_candidatos: int
    n_automatizados: int = 0
    aciertos_automatizados: int = 0
    cota_inferior: float | None = None
    cobertura_certificada: float = 0.0
    auroc: float | None = None
    aurc: float | None = None
    riesgo_global: float | None = None
    ece: float | None = None
    mejor_cota_alcanzada: float | None = None
    margen_fuga: float | None = None
    candidatos: list[Candidato] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def senal_admitida(senal: str) -> tuple[bool, str]:
    s = (senal or "").strip().lower()
    if s in SENALES_PROHIBIDAS:
        return False, "senal_prohibida"
    if s not in SENALES_ADMITIDAS:
        return False, "senal_no_admitida"
    return True, ""


def _rejilla(confs: Sequence[float], max_candidatos: int) -> list[float]:
    """≤ max_candidatos umbrales a partir SOLO de las confianzas (nunca de las etiquetas): valores únicos repartidos por rango."""
    uniq = sorted(set(confs))
    m = max(1, min(int(max_candidatos), MAX_CANDIDATOS))
    if len(uniq) <= m:
        return uniq
    idx = sorted({round(i * (len(uniq) - 1) / (m - 1)) for i in range(m)}) if m > 1 else [0]
    return [uniq[i] for i in idx]


def _resultado_base(**kw: Any) -> ResultadoUmbral:
    return ResultadoUmbral(automatizar=False, umbral=None, **kw)


def certificar_umbral(muestras: Iterable[Sequence[Any]], *, objetivo: float = 0.90, alpha: float = 0.05,
                      max_candidatos: int = MAX_CANDIDATOS, min_calibracion: int = 50, calibrada: bool = True,
                      senal: str = "probabilidad_decision",
                      muestras_fuera_ambito: Sequence[float] | None = None,
                      margen_fuga: float | None = None) -> ResultadoUmbral:
    """Elige el umbral MÁS BAJO (máxima cobertura) cuya cota inferior de Clopper-Pearson (nivel alpha/M, Bonferroni) del acierto
    automatizado sea ≥ objetivo. Si hay ``muestras_fuera_ambito`` (confianzas de la opción elegida en entradas que deben
    rechazarse) y ``margen_fuga``, exige además que la cota superior de la fuga (mismo alpha/M) sea ≤ margen.
    Sin candidato válido -> automatizar=False (se pregunta a la persona)."""
    if not (0.0 < objetivo < 1.0) or not (0.0 < alpha < 1.0):
        raise ValueError("objetivo y alpha deben estar en (0,1)")
    marca = MARCA_CALIBRADA if calibrada else MARCA_SIN_CALIBRAR
    datos = _limpiar(muestras)
    n = len(datos)
    ok_senal, motivo_senal = senal_admitida(senal)
    base = dict(razon="", marca=marca, senal=senal, objetivo=objetivo, alpha=alpha, alpha_ajustado=alpha,
                n_calibracion=n, n_candidatos=0, margen_fuga=margen_fuga)
    # Métricas de ranking siempre que se pueda (informe), aunque no se automatice.
    r = _resultado_base(**base)
    r.auroc, r.aurc, r.ece = auroc(datos), aurc(datos), ece(datos)
    r.riesgo_global = (sum(1 for _, ok in datos if not ok) / n) if n else None
    if not ok_senal:
        r.razon = motivo_senal
        return r
    if not calibrada:
        r.razon = "sin_calibrar"
        return r
    if n == 0 or n < min_calibracion:
        r.razon = "calibracion_insuficiente"
        return r
    confs = [c for c, _ in datos]
    rejilla = _rejilla(confs, max_candidatos)
    m = len(rejilla)
    a_adj = alpha / m
    r.n_candidatos, r.alpha_ajustado = m, a_adj
    fuera = sorted(float(c) for c in (muestras_fuera_ambito or []))
    exigir_fuga = bool(fuera) and margen_fuga is not None
    for t in rejilla:
        sel = [ok for c, ok in datos if c >= t]
        k, nn = sum(sel), len(sel)
        cota = clopper_pearson_inferior(k, nn, a_adj)
        califica = cota >= objetivo
        fuga_sup = None
        if exigir_fuga:
            fugas = sum(1 for c in fuera if c >= t)
            fuga_sup = clopper_pearson_superior(fugas, len(fuera), a_adj)
            califica = califica and fuga_sup <= float(margen_fuga)  # type: ignore[arg-type]
        r.candidatos.append(Candidato(t, nn, k, cota, califica, fuga_sup))
    r.mejor_cota_alcanzada = max(c.cota_inferior for c in r.candidatos)
    buenos = [c for c in r.candidatos if c.califica]
    if not buenos:
        r.razon = "ningun_umbral_califica"
        return r
    mejor = min(buenos, key=lambda c: c.umbral)
    r.automatizar, r.umbral, r.razon = True, mejor.umbral, "umbral_certificado"
    r.n_automatizados, r.aciertos_automatizados = mejor.n, mejor.aciertos
    r.cota_inferior = mejor.cota_inferior
    r.cobertura_certificada = mejor.n / n
    return r


def evaluar_en_prueba(res: ResultadoUmbral, muestras_prueba: Iterable[Sequence[Any]]) -> dict[str, Any]:
    """Aplica el umbral a un conjunto de prueba: acierto de lo automatizado, cobertura y si alcanza el objetivo."""
    datos = _limpiar(muestras_prueba)
    if not res.automatizar or res.umbral is None:
        return {"automatizados": 0, "cobertura": 0.0, "acierto": None, "cumple_objetivo": None, "n": len(datos)}
    sel = [ok for c, ok in datos if c >= res.umbral]
    acierto = (sum(sel) / len(sel)) if sel else None
    return {"automatizados": len(sel), "cobertura": (len(sel) / len(datos)) if datos else 0.0, "acierto": acierto,
            "cumple_objetivo": (acierto >= res.objetivo) if acierto is not None else None, "n": len(datos)}


# ─────────────────────────────── decisiones (contrato con D1) ───────────────────────────────

def con_ninguna(etiquetas: Sequence[str]) -> list[str]:
    """DC-06: «ninguna/no sé» siempre presente (una sola vez, al final)."""
    out = [e for e in dict.fromkeys(etiquetas) if e != NINGUNA]
    out.append(NINGUNA)
    return out


def _confianza_de(decision: dict[str, Any]) -> tuple[str | None, float | None]:
    probs = decision.get("probabilidades") or {}
    opcion = decision.get("opcion")
    if opcion is None or opcion not in probs:
        return None, None
    try:
        p = float(probs[opcion])
    except (TypeError, ValueError):
        return opcion, None
    if math.isnan(p) or not (0.0 <= p <= 1.0):
        return opcion, None
    return opcion, p


def muestras_desde_decisiones(decisiones: Sequence[dict[str, Any]], verdades: Sequence[str]) -> tuple[list[Muestra], bool]:
    """Pares (probabilidad de la opción elegida, acierto) y si TODAS las decisiones venían calibradas."""
    if len(decisiones) != len(verdades):
        raise ValueError("decisiones y verdades deben tener la misma longitud")
    out: list[Muestra] = []
    todas = True
    for d, v in zip(decisiones, verdades, strict=False):
        opcion, p = _confianza_de(d)
        if p is None:
            raise ValueError("decisión sin probabilidad válida para la opción elegida")
        out.append((p, opcion == v))
        todas = todas and bool(d.get("calibrada"))
    return out, todas


def fuga_fuera_ambito(decisiones_fuera: Sequence[dict[str, Any]], res: ResultadoUmbral) -> dict[str, Any]:
    """Fuga = entradas que deben rechazarse y que se AUTOMATIZARÍAN con una opción distinta de «ninguna»."""
    n = len(decisiones_fuera)
    fugas = sum(1 for d in decisiones_fuera if decidir(d, res)["automatizar"])
    a = res.alpha_ajustado if res.alpha_ajustado else res.alpha
    return {"n": n, "fugas": fugas, "fuga": (fugas / n) if n else None,
            "cota_superior": clopper_pearson_superior(fugas, n, a) if n else None}


def cumple_margen_fuga(medida: dict[str, Any], margen: float) -> bool:
    cs = medida.get("cota_superior")
    return cs is not None and cs <= margen


def decidir(decision: dict[str, Any], res: ResultadoUmbral | None) -> dict[str, Any]:
    """¿Puede esta decisión saltarse la pregunta a la persona? Solo si: hay umbral certificado, la decisión está calibrada, la
    opción no es «ninguna» y su probabilidad ≥ umbral. En cualquier otro caso automatizar=False (preguntar)."""
    opcion, p = _confianza_de(decision or {})
    marca = MARCA_CALIBRADA if (decision or {}).get("calibrada") else MARCA_SIN_CALIBRAR
    sal = {"opcion": opcion, "probabilidad": p, "marca": marca, "automatizar": False, "razon": ""}
    if res is None or not res.automatizar or res.umbral is None:
        sal["razon"] = "sin_umbral_valido"
    elif marca != MARCA_CALIBRADA:
        sal["razon"] = "sin_calibrar"
    elif p is None:
        sal["razon"] = "probabilidad_invalida"
    elif opcion == NINGUNA:
        sal["razon"] = "opcion_ninguna"
    elif p < res.umbral:
        sal["razon"] = "bajo_umbral"
    else:
        sal["automatizar"], sal["razon"] = True, "umbral_certificado"
    return sal


# ─────────────────────────────── cascada pequeño -> mayor (DC-06) ───────────────────────────────

def evaluar_cascada(items_prueba: Sequence[dict[str, Any]], res: ResultadoUmbral, *, coste_pequeno: float = 1.0,
                    coste_mayor: float = 4.0, tolerancia: float = 0.0, min_prueba: int = 30) -> dict[str, Any]:
    """Mide la cascada en una partición de PRUEBA. Cada item: {conf_pequeno, correcta_pequeno, correcta_mayor}.
    Resuelve el pequeño si conf ≥ umbral (coste_pequeno); si no, escala (coste_pequeno + coste_mayor). Base: el mayor solo.
    ``activa`` solo si el umbral certifica algo, hay ahorro de cómputo medido y la precisión no baja más de ``tolerancia``."""
    n = len(items_prueba)
    sal: dict[str, Any] = {"n": n, "activa": False, "razon": "", "umbral": res.umbral, "cobertura_pequeno": 0.0,
                           "acierto_cascada": None, "acierto_mayor": None, "coste_cascada": None, "coste_mayor_solo": None,
                           "ahorro": None}
    if n < min_prueba:
        sal["razon"] = "prueba_insuficiente"
        return sal
    acierto_mayor = sum(1 for i in items_prueba if i["correcta_mayor"]) / n
    sal["acierto_mayor"], sal["coste_mayor_solo"] = acierto_mayor, coste_mayor * n
    if not res.automatizar or res.umbral is None:
        sal["razon"] = "umbral_no_certifica"          # la cascada se reduciría al mayor más su latencia
        return sal
    resueltos = [i for i in items_prueba if float(i["conf_pequeno"]) >= res.umbral]
    aciertos = sum(1 for i in items_prueba
                   if (i["correcta_pequeno"] if float(i["conf_pequeno"]) >= res.umbral else i["correcta_mayor"]))
    coste = coste_pequeno * n + coste_mayor * (n - len(resueltos))
    sal.update(cobertura_pequeno=len(resueltos) / n, acierto_cascada=aciertos / n, coste_cascada=coste,
               ahorro=1.0 - coste / (coste_mayor * n))
    if sal["ahorro"] <= 0.0:
        sal["razon"] = "sin_ahorro"
    elif sal["acierto_cascada"] < acierto_mayor - tolerancia:
        sal["razon"] = "perdida_de_precision"
    else:
        sal["activa"], sal["razon"] = True, "ahorro_sin_perdida"
    return sal


def cascada_por_segmento(calibracion: dict[str, Sequence[dict[str, Any]]], prueba: dict[str, Sequence[dict[str, Any]]], *,
                         objetivo: float = 0.90, alpha: float = 0.05, **kw: Any) -> dict[str, dict[str, Any]]:
    """Por segmento (tipo de decisión): umbral con garantía en calibración y medición en prueba. Solo ``activa`` donde mide bien."""
    out: dict[str, dict[str, Any]] = {}
    cost_kw = {k: kw.pop(k) for k in ("coste_pequeno", "coste_mayor", "tolerancia", "min_prueba") if k in kw}
    for seg, cal in calibracion.items():
        res = certificar_umbral([(i["conf_pequeno"], i["correcta_pequeno"]) for i in cal], objetivo=objetivo, alpha=alpha, **kw)
        ev = evaluar_cascada(prueba.get(seg, []), res, **cost_kw)
        ev["umbral_info"] = {"razon": res.razon, "cobertura_certificada": res.cobertura_certificada,
                             "cota_inferior": res.cota_inferior, "auroc": res.auroc, "aurc": res.aurc}
        out[seg] = ev
    return out
