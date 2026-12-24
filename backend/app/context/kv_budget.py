"""kv_budget.py — coste de la caché KV por token y contexto que cabe, POR MÓDULO (lote K1, 07/11/2026).

Principio (Andromeda es modular): el coste se DERIVA de lo que cada modelo declara en /api/show (`model_info`) y se CONTRASTA con
lo MEDIDO (pendiente de la huella en /api/ps entre dos `num_ctx`, que ya aprende core/memory_profile). Sin tablas de nombres.

  bytes/token = Σ_capas cabezas_KV × (dim_clave + dim_valor) × bytes_por_elemento        (f16 → 2 bytes)

Ejemplo del enunciado: Llama 3 8B (32 capas, 8 cabezas KV, 128+128, f16) → 131.072 B/token = 1 GiB a 8.192 tokens.
Límites (sin verificar en Ollama real): con ventana deslizante (gemma3) la fórmula es una COTA SUPERIOR; con
OLLAMA_KV_CACHE_TYPE=q8_0/q4_0 en el servidor ocupa menos (no se puede saber desde aquí: por eso manda la medida).
Uso: solo RECORTA el contexto si no cabe; nunca lo sube «porque cabe» (decisión del guion K1).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

BYTES_F16 = 2
GIB = 1024 ** 3
MEDIDA_PREVALECE = 0.15        # si declarado y medido difieren más de un 15 %, manda lo medido (umbral propuesto, calibrar)
MARGEN_GIB = 1.5               # buffers de cómputo y del sistema por encima de pesos + caché (propuesta, calibrar)
PASO = 1024                    # el contexto se redondea a múltiplos de 1.024
MINIMO = 2048
# Patrón local:global de las arquitecturas con ventana deslizante intercalada (1 capa global cada N). Es un dato de la
# ARQUITECTURA (no del nombre del modelo) y se usa solo si model_info no trae `attention.sliding_window_pattern`.
# Medido 07/11 en M4 Max (gemma3:27b, 62 capas): 78,2 MiB/1k reales; 10 capas globales → 78,1 declarados.
PATRON_VENTANA = {"gemma3": 6, "gemma3n": 5, "gemma2": 2}


@dataclass(frozen=True)
class KvInfo:
    bytes_per_token: int | None = None
    origen: str = "desconocido"            # declarado | medido | desconocido
    declarado: int | None = None
    medido: int | None = None
    ventana_deslizante: int | None = None
    capas: int | None = None

    @property
    def mib_por_1k(self) -> float | None:
        return round(self.bytes_per_token * 1000 / 1024 ** 2, 1) if self.bytes_per_token else None

    def as_dict(self) -> dict:
        return {"bytes_por_token": self.bytes_per_token, "mib_por_1000_tokens": self.mib_por_1k, "origen": self.origen,
                "declarado": self.declarado, "medido": self.medido, "ventana_deslizante": self.ventana_deslizante,
                "capas": self.capas}


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None


def declared_bytes_per_token(model_info: dict | None) -> tuple[int | None, int | None, int | None]:
    """(bytes/token, capas, ventana deslizante) a partir de model_info. None si faltan campos (→ comportamiento actual)."""
    info = model_info or {}
    arch = str(info.get("general.architecture") or "")

    def g(suf: str):
        if arch and f"{arch}.{suf}" in info:
            return info[f"{arch}.{suf}"]
        return next((v for k, v in info.items() if str(k).endswith("." + suf)), None)

    capas = _num(g("block_count"))
    if not capas:
        return None, None, None
    capas = int(capas)
    hq = g("attention.head_count")
    hkv = g("attention.head_count_kv")
    if isinstance(hq, list):                                  # algunos modelos lo dan por capa
        hq = max((x for x in hq if _num(x)), default=None)
    if isinstance(hkv, list):
        por_capa = [float(x) for x in hkv if _num(x)]
        cabezas_total = sum(por_capa) if len(por_capa) == capas else None
    else:
        k = _num(hkv) or _num(hq)
        cabezas_total = k * capas if k else None
    kl, vl = _num(g("attention.key_length")), _num(g("attention.value_length"))
    if not (kl and vl):
        emb, nq = _num(g("embedding_length")), _num(hq)
        dim = emb / nq if emb and nq else None
        kl, vl = kl or dim, vl or dim
    if not (cabezas_total and kl and vl):
        return None, capas, None
    ventana = _num(g("attention.sliding_window"))
    if ventana:
        # Con ventana deslizante las capas locales guardan como mucho `ventana` tokens (coste fijo, ya va en la base):
        # lo que CRECE con el contexto son solo las capas globales.
        patron = _num(g("attention.sliding_window_pattern")) or PATRON_VENTANA.get(arch)
        if patron and patron > 1:
            globales = max(1, capas // int(patron))
            cabezas_total = cabezas_total * globales / capas
    return int(cabezas_total * (kl + vl) * BYTES_F16), capas, int(ventana) if ventana else None


def kv_info(model: str, model_info: dict | None, *, digest: str | None = None) -> KvInfo:
    """Combina lo declarado con lo medido por memory_profile (pendiente GiB/1.000 tokens)."""
    dec, capas, ventana = declared_bytes_per_token(model_info)
    med = None
    try:
        from app.providers import memory_profile
        s = memory_profile.slope_gib_per_1k(model, digest=digest)
        med = int(s * GIB / 1000) if s and s > 0 else None
    except Exception:                                          # noqa: BLE001 — sin medida: lo declarado
        med = None
    # Medido 07/11: con qwen3 la pendiente de memory_profile salió +44 % sobre lo declarado, mientras que una medida limpia
    # (dos num_ctx, mismo runner) coincidió con lo declarado al 2 %. La KV real solo puede ser MENOR que la f16 declarada
    # (servidor con OLLAMA_KV_CACHE_TYPE q8_0/q4_0); una medida MAYOR es ruido (búferes de cómputo, otro runner) → se ignora.
    if med and (not dec or (dec - med) / dec > MEDIDA_PREVALECE):
        return KvInfo(med, "medido", dec, med, ventana, capas)
    if dec:
        return KvInfo(dec, "declarado", dec, med, ventana, capas)
    return KvInfo(None, "desconocido", None, med, ventana, capas)


def fit_ctx(gpu_budget_gib: float | None, weights_gib: float | None, bytes_per_token: int | None,
            margin_gib: float = MARGEN_GIB) -> int | None:
    """Contexto máximo que cabe: (presupuesto − pesos − margen) / bytes por token, redondeado hacia abajo a 1.024.
    None si falta algún dato (→ no se recorta nada)."""
    if not (gpu_budget_gib and weights_gib and bytes_per_token) or gpu_budget_gib <= 0 or bytes_per_token <= 0:
        return None
    libre = (gpu_budget_gib - weights_gib - margin_gib) * GIB
    if libre <= 0:
        return MINIMO
    return max(MINIMO, int(math.floor(libre / bytes_per_token / PASO) * PASO))


# ── Cálculo por modelo, con caché, para el chat y el agente ─────────────────────────────────────────────────────────────
_CACHE: dict[tuple[str, str], dict] = {}


async def model_budget(base_url: str, model: str, gpu_budget_gib: float | None, *, fetch_show=None, fetch_tags=None) -> dict:
    """{kv: KvInfo, peso_gib, max_ctx, cabe_ctx}. Usa /api/show (model_info) y /api/tags (tamaño de los pesos); los pesos
    medidos (base de la recta de memory_profile) prevalecen. Se cachea por (url, modelo)."""
    key = (base_url, model)
    if key in _CACHE and _CACHE[key].get("presupuesto") == gpu_budget_gib:
        return _CACHE[key]
    import httpx

    async def _show(url: str, name: str) -> dict:
        async with httpx.AsyncClient(timeout=15, trust_env=False) as c:
            r = await c.post(f"{url.rstrip('/')}/api/show", json={"model": name})
            r.raise_for_status()
            return r.json()

    async def _tags(url: str) -> dict:
        async with httpx.AsyncClient(timeout=10, trust_env=False) as c:
            r = await c.get(f"{url.rstrip('/')}/api/tags")
            r.raise_for_status()
            return r.json()
    show, tags = {}, {}
    try:
        show = await (fetch_show or _show)(base_url, model)
    except Exception:                                          # noqa: BLE001
        show = {}
    try:
        tags = await (fetch_tags or _tags)(base_url)
    except Exception:                                          # noqa: BLE001
        tags = {}
    info = show.get("model_info") or {}
    m = next((x for x in (tags.get("models") or []) if x.get("name") == model or x.get("model") == model), {}) or {}
    digest = m.get("digest")
    kv = kv_info(model, info, digest=digest)
    peso = None
    try:
        from app.providers import memory_profile
        peso = memory_profile.base_gib(model, digest=digest)
    except Exception:                                          # noqa: BLE001
        peso = None
    if not peso and m.get("size"):
        peso = float(m["size"]) / GIB
    mx = next((int(v) for k, v in info.items() if str(k).endswith(".context_length") and _num(v)), None)
    cabe = fit_ctx(gpu_budget_gib, peso, kv.bytes_per_token)
    if cabe and mx:
        cabe = min(cabe, mx)
    out = {"kv": kv, "peso_gib": round(peso, 2) if peso else None, "max_ctx": mx, "cabe_ctx": cabe, "presupuesto": gpu_budget_gib}
    _CACHE[key] = out
    return out


def clear_cache() -> None:
    _CACHE.clear()
