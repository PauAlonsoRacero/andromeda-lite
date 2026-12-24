"""
Catálogo de modelos de Ollama + clasificación en tiers por requisitos reales.

Los tiers se basan en CUÁNTA VRAM hace falta para correr el modelo cómodamente,
y se asocian a GPUs de referencia concretas (NVIDIA / AMD / Intel, sobremesa y portátil).
La velocidad (tokens/s) se ESTIMA a partir del ancho de banda de memoria de la GPU
y el tamaño del modelo en memoria — es una estimación, no una medida real.
"""
from __future__ import annotations


# ── Tiers por VRAM necesaria ────────────────────────────────────────────────
# La VRAM es el factor que decide si un modelo CORRE o no. Por eso es la base.
#   T1: hasta ~6 GB VRAM   → entra en cualquier GPU moderna, incluso portátiles
#   T2: ~6-12 GB VRAM      → GPU de gama media (RTX 3060 8GB, 4060, etc.)
#   T3: ~12-24 GB VRAM     → GPU buena (RTX 4070 Ti / 5070 Ti 16GB, 3090, 4090)
#   T4: 24+ GB VRAM        → GPU tope o multi-GPU (A6000, 2x4090, etc.)
TIER_VRAM_LIMITS = {1: 6.0, 2: 12.0, 3: 24.0}  # T4 = lo que pase de 24

TIER_INFO = {
    1: {
        "name": "T1 · Ligero",
        "vram_range": "hasta 6 GB",
        "desc": "Corre en casi cualquier GPU moderna, incluso portátiles modestos.",
        "gpus_desktop": ["RTX 3050 8GB", "RTX 3060 8GB", "RTX 4060", "RX 6600 8GB", "Arc A750 8GB"],
        "gpus_laptop": ["RTX 3050 Ti Laptop", "RTX 4050 Laptop 6GB", "RTX 4060 Laptop 8GB"],
    },
    2: {
        "name": "T2 · Medio",
        "vram_range": "6 – 12 GB",
        "desc": "GPU de gama media. Equilibrio entre calidad y recursos.",
        "gpus_desktop": ["RTX 3060 12GB", "RTX 4060 Ti 8/16GB", "RTX 5060 Ti", "RX 6700 XT 12GB", "RX 7700 XT"],
        "gpus_laptop": ["RTX 4070 Laptop 8GB", "RTX 4080 Laptop 12GB", "RTX 5070 Laptop"],
    },
    3: {
        "name": "T3 · Potente",
        "vram_range": "12 – 24 GB",
        "desc": "GPU buena. Para modelos grandes con calidad alta.",
        "gpus_desktop": ["RTX 4070 Ti Super 16GB", "RTX 5070 Ti 16GB", "RTX 3090 24GB", "RTX 4090 24GB", "RX 7900 XTX 24GB"],
        "gpus_laptop": ["RTX 4090 Laptop 16GB", "RTX 5090 Laptop 24GB"],
    },
    4: {
        "name": "T4 · Enorme",
        "vram_range": "24+ GB",
        "desc": "GPU tope de gama o varias GPUs. Modelos enormes, máxima calidad.",
        "gpus_desktop": ["RTX 5090 32GB", "RTX A6000 48GB", "2x RTX 4090", "AMD MI300"],
        "gpus_laptop": ["No recomendado en portátil — requiere sobremesa o servidor"],
    },
}


def estimate_vram(params_b: float, quant: str = "Q4") -> float:
    """
    Estima la VRAM (GB) necesaria para correr el modelo.
    Incluye los pesos + overhead de KV cache y contexto.
    """
    # GB por cada billón de parámetros según cuantización
    factor = {"Q4": 0.65, "Q5": 0.75, "Q8": 1.1, "F16": 2.0}.get(quant, 0.65)
    weights = (params_b or 0) * factor
    # Overhead: KV cache + activaciones + contexto (~20% o mínimo 0.8GB)
    overhead = max(weights * 0.2, 0.8)
    return round(weights + overhead, 1)


def classify_tier(params_b: float, vram_gb: float = 0) -> int:
    """
    Encasilla el modelo en T1-T4 según la VRAM que necesita para correr.
    Si no se pasa vram, se estima a partir de los parámetros.
    """
    if vram_gb <= 0:
        vram_gb = estimate_vram(params_b)
    if vram_gb <= TIER_VRAM_LIMITS[1]: return 1
    if vram_gb <= TIER_VRAM_LIMITS[2]: return 2
    if vram_gb <= TIER_VRAM_LIMITS[3]: return 3
    return 4


# ── Ancho de banda de memoria de GPUs comunes (GB/s) ────────────────────────
# La velocidad de inferencia (tokens/s) depende sobre todo del ancho de banda,
# porque generar cada token requiere leer todos los pesos del modelo de memoria.
GPU_BANDWIDTH = {
    # NVIDIA sobremesa
    "rtx 3050": 224, "rtx 3060": 360, "rtx 3060 ti": 448, "rtx 3070": 448,
    "rtx 3080": 760, "rtx 3090": 936,
    "rtx 4060": 272, "rtx 4060 ti": 288, "rtx 4070": 504, "rtx 4070 ti": 504,
    "rtx 4070 ti super": 672, "rtx 4080": 717, "rtx 4090": 1008,
    "rtx 5060": 448, "rtx 5070": 672, "rtx 5070 ti": 896, "rtx 5080": 960, "rtx 5090": 1792,
    # NVIDIA portátil (menor ancho de banda que sobremesa)
    "rtx 4050 laptop": 192, "rtx 4060 laptop": 256, "rtx 4070 laptop": 256,
    "rtx 4080 laptop": 432, "rtx 4090 laptop": 576, "rtx 5070 laptop": 384,
    # AMD
    "rx 6600": 224, "rx 6700 xt": 384, "rx 6800": 512, "rx 6900 xt": 512,
    "rx 7700 xt": 432, "rx 7800 xt": 624, "rx 7900 xtx": 960,
    # Intel
    "arc a750": 512, "arc a770": 560, "arc b580": 456,
    # Apple Silicon (memoria unificada)
    "m1": 68, "m1 pro": 200, "m1 max": 400, "m2": 100, "m2 pro": 200,
    "m2 max": 400, "m3": 100, "m3 pro": 150, "m3 max": 400, "m4": 120, "m4 max": 546,
}


def estimate_tokens_per_sec(params_b: float, bandwidth_gbs: float, quant: str = "Q4") -> float:
    """
    Estima tokens/s = ancho_de_banda / tamaño_del_modelo_en_memoria.
    Es la fórmula estándar (memory-bound). Aplica ~70% de eficiencia real.
    """
    if params_b <= 0 or bandwidth_gbs <= 0:
        return 0
    factor = {"Q4": 0.65, "Q5": 0.75, "Q8": 1.1, "F16": 2.0}.get(quant, 0.65)
    model_size_gb = params_b * factor
    if model_size_gb <= 0:
        return 0
    theoretical = bandwidth_gbs / model_size_gb
    return round(theoretical * 0.7, 1)  # 70% eficiencia real


def lookup_bandwidth(gpu_name: str) -> float:
    """Busca el ancho de banda de una GPU por nombre (fuzzy)."""
    if not gpu_name:
        return 0
    n = gpu_name.lower().strip()
    # Match exacto primero
    if n in GPU_BANDWIDTH:
        return GPU_BANDWIDTH[n]
    # Match parcial (el nombre detectado suele tener texto extra)
    best = 0
    best_len = 0
    for key, bw in GPU_BANDWIDTH.items():
        if key in n and len(key) > best_len:
            best = bw
            best_len = len(key)
    return best


# ── Catálogo curado de modelos ──────────────────────────────────────────────
CATALOG = [
    # ── Novedades sep–nov 2026 (07/11/2026). `verified: True` = etiqueta vista en ollama.com; False = solo en fuentes
    #    secundarias (la interfaz lo dice y el notebook de mediciones lo comprueba al descargar). `size_gb` = descarga real
    #    (MoE y pesos ternarios no siguen la regla params × 0,65); `active_b` = parámetros activos (velocidad de un MoE). ──
    {'name': 'mimo-v2.6:9b',
     'family': 'MiMo V2.6',
     'params_b': 9,
     'description': 'Xiaomi (Nov 2026): 9B for code and agent workflows, with image input, tools and thinking.',
     'uses': ['Código', 'Agentes', 'Visión'],
     'tags': ['coding', 'general', 'vision', 'reasoning'],
     'context': 131072,
     'license': 'MIT',
     'verified': True,
     'source': 'ollama.com (07/11/2026)',
     'added': '2026-11-07'},
    {'name': 'flint:40b',
     'family': 'Flint',
     'params_b': 39.8,
     'description': 'Recursive (Oct 2026): 39.8B MoE (~2.5B active) built for coding agents; 256K context.',
     'uses': ['Código', 'Agentes'],
     'tags': ['coding', 'reasoning'],
     'context': 262144,
     'license': 'ver ficha',
     'verified': True,
     'source': 'ollama.com (07/11/2026)',
     'added': '2026-11-07',
     'size_gb': 23,
     'active_b': 2.5},
    {'name': 'bonsai-2:9b',
     'family': 'Bonsai 2',
     'params_b': 9,
     'description': 'Prism ML (Oct 2026): ternary 9B, 256K context, vision, tools and thinking in ~3 GB.',
     'uses': ['General', 'Visión', 'Documentos largos'],
     'tags': ['general', 'vision', 'reasoning'],
     'context': 262144,
     'license': 'Apache 2.0',
     'verified': True,
     'source': 'ollama.com (07/11/2026)',
     'added': '2026-11-07',
     'size_gb': 3.2},
    {'name': 'qwen3.5:9b',
     'family': 'Qwen 3.5',
     'params_b': 9,
     'description': 'Alibaba: multimodal 9B with 256K context.',
     'uses': ['General', 'Visión', 'Documentos largos'],
     'tags': ['general', 'vision', 'reasoning'],
     'context': 262144,
     'license': 'Apache 2.0',
     'verified': True,
     'source': 'registry.ollama.ai/library (listado visto el 30/11/2026)',
     'added': '2026-11-07'},
    {'name': 'qwen3.8:27b',
     'family': 'Qwen 3.8',
     'params_b': 27,
     'description': 'Alibaba: Qwen más reciente (ago 2026), 27B denso multimodal con 256K de contexto.',
     'uses': ['General', 'Visión', 'Código', 'Documentos largos'],
     'tags': ['general', 'vision', 'coding', 'reasoning'],
     'context': 262144,
     'license': 'Apache 2.0',
     'verified': True,
     'source': 'convly.ai (28/11/2026): qwen3.8:27b 18 GB; Hugging Face Qwen/Qwen3.8-27B',
     'added': '2026-12-05'},
    {'name': 'qwen3.6:35b-a3b',
     'family': 'Qwen 3.6',
     'params_b': 35,
     'description': 'Alibaba: 35B MoE (3B active) for agentic coding; fast for its size.',
     'uses': ['Código', 'Agentes'],
     'tags': ['coding', 'general', 'reasoning'],
     'context': 262144,
     'license': 'Apache 2.0',
     'verified': True,
     'source': 'ollama.com/library/qwen3.6:35b-a3b (30/11/2026): 23 GB, vision/tools/thinking',
     'added': '2026-11-07',
     'size_gb': 23,
     'active_b': 3},
    {'name': 'gemma4:31b',
     'family': 'Gemma 4',
     'params_b': 31,
     'description': 'Google: largest dense Gemma 4, vision and thinking, 256K context.',
     'uses': ['General', 'Visión', 'Razonamiento'],
     'tags': ['general', 'vision', 'reasoning'],
     'context': 262144,
     'license': 'Apache 2.0',
     'verified': True,
     'source': 'registry.ollama.ai/library (listado visto el 30/11/2026)',
     'added': '2026-11-07',
     'size_gb': 19.5},
    {'name': 'lfm2.5:24b',
     'family': 'LFM2.5',
     'params_b': 24,
     'description': 'Liquid AI: 24B MoE (~2B active) tuned for tool calling.',
     'uses': ['Agentes', 'Herramientas'],
     'tags': ['general'],
     'context': 131072,
     'license': 'LFM Open',
     'verified': False,
     'source': 'fuente secundaria (benchlm.ai / convly.ai, 06/11/2026): comprobar la etiqueta',
     'added': '2026-11-07',
     'size_gb': 15,
     'active_b': 2},
    # ── Novedades 5 dic 2026 (leídas en ollama.com el 05/12/2026; solo locales: los «cloud» no entran en Lite). La versión mínima de
    #    Ollama no figura en casi ninguna ficha: comprobar al descargar. ──
    {'name': 'flint-1.1:40b-a2b',
     'family': 'Flint 1.1',
     'params_b': 39.8,
     'description': 'Recursive (Dec 2026): Flint 1.1, same 39.8B MoE (~2.5B active) with new post-training for coding, tool use and agents; 256K context. 4-bit loses 1.2 pts vs full (vendor figure).',
     'uses': ['Código', 'Agentes'],
     'tags': ['coding', 'reasoning'],
     'context': 262144,
     'license': 'Apache 2.0',
     'verified': True,
     'source': 'ollama.com (05/12/2026)',
     'added': '2026-12-05',
     'size_gb': 24,
     'active_b': 2.5},
    {'name': 'qwen3-embedding:0.6b',
     'family': 'Qwen3 Embedding',
     'params_b': 0.6,
     'description': 'Alibaba: multilingual embeddings, 1024 dims. Measured on M4 Max: 47 ms/query, recall@3 4/4.',
     'uses': ['Embeddings', 'RAG', 'Búsqueda'],
     'tags': ['embedding'],
     'context': 32768,
     'license': 'Apache 2.0',
     'verified': True,
     'source': 'ollama.com (07/11/2026)',
     'added': '2026-11-07',
     'size_gb': 0.6},
    {'name': 'qwen3-embedding:4b',
     'family': 'Qwen3 Embedding',
     'params_b': 4,
     'description': 'Alibaba: higher-quality multilingual embeddings (2560 dims).',
     'uses': ['Embeddings', 'RAG'],
     'tags': ['embedding'],
     'context': 32768,
     'license': 'Apache 2.0',
     'verified': True,
     'source': 'ollama.com (07/11/2026)',
     'added': '2026-11-07'},
    {'name': 'qwen3-embedding:8b',
     'family': 'Qwen3 Embedding',
     'params_b': 8,
     'description': 'Alibaba: top-quality multilingual embeddings (4096 dims).',
     'uses': ['Embeddings', 'RAG'],
     'tags': ['embedding'],
     'context': 32768,
     'license': 'Apache 2.0',
     'verified': True,
     'source': 'ollama.com (07/11/2026)',
     'added': '2026-11-07'},
    {'name': 'bge-m3',
     'family': 'BGE-M3',
     'params_b': 0.567,
     'description': 'BAAI: multilingual dense embeddings, 1024 dims, robust for Spanish.',
     'uses': ['Embeddings', 'RAG', 'Búsqueda'],
     'tags': ['embedding'],
     'context': 8192,
     'license': 'MIT',
     'verified': True,
     'source': 'ollama.com (07/11/2026)',
     'added': '2026-11-07'},
    {'name': 'snowflake-arctic-embed2:568m',
     'family': 'Arctic Embed 2',
     'params_b': 0.568,
     'description': 'Snowflake: multilingual retrieval embeddings.',
     'uses': ['Embeddings', 'RAG'],
     'tags': ['embedding'],
     'context': 8192,
     'license': 'Apache 2.0',
     'verified': True,
     'source': 'ollama.com (07/11/2026)',
     'added': '2026-11-07'},
    {'name': 'granite-embedding:278m',
     'family': 'Granite Embedding',
     'params_b': 0.278,
     'description': 'IBM: multilingual embeddings.',
     'uses': ['Embeddings', 'RAG'],
     'tags': ['embedding'],
     'context': 512,
     'license': 'Apache 2.0',
     'verified': True,
     'source': 'ollama.com (07/11/2026)',
     'added': '2026-11-07'},
    {'name': 'nomic-embed-text-v2-moe',
     'family': 'Nomic Embed v2',
     'params_b': 0.475,
     'description': 'Nomic: multilingual MoE embeddings.',
     'uses': ['Embeddings', 'RAG'],
     'tags': ['embedding'],
     'context': 512,
     'license': 'Apache 2.0',
     'verified': True,
     'source': 'ollama.com (07/11/2026)',
     'added': '2026-11-07'},
    # ── Generaciones de 2026 (verificadas contra la biblioteca de Ollama en
    #    agosto de 2026; comprobar la etiqueta exacta antes de descargar) ──
    {
        "name": "gemma4:12b", "family": "Gemma 4", "params_b": 12,
        "description": "Gemma 4 with vision, tools and thinking. Fits a 12 GB GPU. Great multilingual.",
        "uses": ["General", "Visión", "Multilingüe", "Documentos"], "tags": ["general", "vision"],
        "context": 262144, "license": "Apache 2.0",
        # 01-dic: fuera de la lista oficial vista el 30-nov, pero MEDIDO en el Mac de Pau (11.9B Q4_K_M, 26-nov).
        # 15-dic: la ficha de Ollama ya lista gemma4:12b (7,7–8,0 GB, 256K; el audio es solo de E2B/E4B): etiqueta verificada.
        "verified": True, "size_gb": 8.0,
        "source": "ollama.com/library/gemma4 (15/12/2026): 12b 7,7–8,0 GB, 256K; medido en el Mac de Pau (digest 4eb23ef1…)",
    },
    {
        "name": "gpt-oss:20b", "family": "gpt-oss", "params_b": 20,
        "description": "OpenAI's open-weight model. Runs on 16 GB of RAM, 128K context, good at tools.",
        "uses": ["General", "Razonamiento", "Herramientas"], "tags": ["general", "reasoning"],
        "context": 131072, "license": "Apache 2.0",
    },
    # ── Generación reciente ──────────────────────────────────────────────────
    {
        "name": "nomic-embed-text", "family": "Nomic Embed", "params_b": 0.137,
        "description": "Embeddings model for semantic search and RAG.",
        "uses": ["Embeddings", "RAG", "Búsqueda"], "tags": ["embedding"],
        "context": 8192, "license": "Apache 2.0",
    },
]


# Candidatos «sin medir» del 30-nov (lote CATALOGO-CANDIDATOS-30NOV): fichas en `core/model_candidates.py` (el catálogo tiene techo de
# líneas, qa08). Se anteponen a CATALOG y marcan los que ya estaban; `candidatos_eval()` los lista para `eval.evaluar --candidatos`.
from app.models.candidates import aplicar as _aplicar_candidatos  # noqa: E402

_aplicar_candidatos(CATALOG)


def candidatos_eval() -> list[str]:
    """Etiquetas que la evaluación automática debe medir si están instaladas (orden del catálogo). Nunca descarga nada."""
    return [m["name"] for m in CATALOG if m.get("eval_candidato")]


# ── Capacidad de herramientas (tool-calling: crear archivos, MCP, etc.) ──────
# Andromeda usa un protocolo de herramientas basado en prompt, así que la
# capacidad real depende de lo bien que el modelo siga instrucciones de formato.
# Marcamos como capaces las familias modernas con buen seguimiento de
# instrucciones, y excluimos modelos viejos/diminutos/especializados que fallan
# (p. ej. llama2) o que no son de chat (embeddings, visión pura).
_TOOL_CAPABLE = (
    "qwen4", "inkling", "ornith", "bonsai", "mimo", "flint", "lfm2.5", "granite4",   # 15-dic: familias de la biblioteca revisada
    "qwen3.8", "qwen3.6", "qwen3.5", "gemma4", "gpt-oss", "glm-4", "devstral", "qwen3-coder",
    "qwen2.5", "qwen3", "qwen2", "qwq",          # Qwen modernos
    "llama3.1", "llama3.2", "llama3.3", "llama-3.1", "llama-3.2", "llama-3.3",
    "mistral", "mixtral", "ministral", "mathstral",  # Mistral (0.3+)
    "command-r", "command-a",
    "hermes3", "nous-hermes2", "firefunction",
    "granite3", "granite-3", "nemotron",
    "deepseek-coder-v2", "deepseek-v2", "deepseek-v3", "deepseek-r1",
    "phi4", "phi-4", "smollm2", "codestral",
)
# Nunca capaces (aunque el nombre contenga un prefijo de arriba).
_TOOL_INCAPABLE = (
    "embed", "embedding", "bge", "nomic", "minilm", "e5-",  # embeddings
    "d3:", "decider", "laya", "molmo",                      # modelos de decisión (no conversan) y visión pura
    "llava", "bakllava", "moondream",                       # visión pura
    "llama2", "llama-2", "codellama", "tinyllama", "tinydolphin",
    "orca-mini", "vicuna", "alpaca", "stablelm2:1", "gemma:2b", "phi:",
)


def supports_tools(model_name: str) -> bool:
    """True si el modelo es fiable usando herramientas (crear archivos, MCP)."""
    if not model_name:
        return False
    n = model_name.lower()
    if any(bad in n for bad in _TOOL_INCAPABLE):
        return False
    if any(good in n for good in _TOOL_CAPABLE):
        return True
    # Heurística por tamaño para familias no listadas: <3B suele fallar salvo coders.
    try:
        import re as _re
        mb = _re.search(r"(\d+(?:\.\d+)?)\s*b", n)
        if mb and float(mb.group(1)) < 3 and "coder" not in n and "code" not in n:
            return False
    except Exception:
        pass
    # Por defecto, los modelos modernos de chat se consideran capaces.
    return True


def enrich_model(m: dict, quant: str = "Q4", user_bandwidth: float = 0, user_vram: float = 0) -> dict:
    """Añade a un modelo: VRAM, tier, GPUs de referencia, velocidad estimada y si cabe en tu GPU."""
    vram = estimate_vram(m["params_b"], quant)
    if m.get("size_gb"):                      # tamaño real de la descarga (MoE, ternarios): pesos + 20 % (mín. 0,8 GB) de KV/buffers
        vram = round(max(m["size_gb"] * 1.2, m["size_gb"] + 0.8), 1)
    tier = classify_tier(m["params_b"], vram)
    info = TIER_INFO[tier]

    enriched = {
        **m,
        "vram_estimated_gb": vram,
        "tier": tier,
        "tier_name": info["name"],
        "tier_vram_range": info["vram_range"],
        "tier_desc": info["desc"],
        "supports_tools": supports_tools(m["name"]),
        "gpus_desktop": info["gpus_desktop"],
        "gpus_laptop": info["gpus_laptop"],
    }

    # Velocidad estimada según el hardware del usuario (si lo conocemos)
    if user_bandwidth > 0:
        # Un MoE solo lee los parámetros activos por token; un ternario, su tamaño real (≈ size_gb / 0,65 «B equivalentes»).
        eff_b = m.get("active_b") or (m["size_gb"] / 0.65 if m.get("size_gb") and m["size_gb"] < m["params_b"] * 0.5 else m["params_b"])
        tps = estimate_tokens_per_sec(eff_b, user_bandwidth, quant)
        if m.get("active_b"):
            tps = round(tps * 0.5, 1)         # enrutado de expertos + atención sobre el total: un MoE no rinde como un denso pequeño
        tps = min(tps, 150.0)                 # por debajo de ~3B manda el cómputo, no el ancho de banda: la fórmula ya no vale
        enriched["est_tokens_per_sec"] = tps
        # NEW-35: es una ESTIMACIÓN por ancho de banda, no una medida. La interfaz no debe presentarla como dato medido.
        enriched["speed_source"] = "estimated"
        if m.get("active_b"):
            # MoE: si el total no cabe en VRAM, los expertos se leen desde RAM o disco y el primer token puede tardar
            # mucho (minutos con poca RAM). Sin medición propia en este equipo no se promete velocidad.
            enriched["moe_warning"] = "first_token_may_be_slow"
        # Clasificar la experiencia
        if tps >= 40: enriched["speed_label"] = "Muy rápido"
        elif tps >= 20: enriched["speed_label"] = "Rápido"
        elif tps >= 10: enriched["speed_label"] = "Usable"
        elif tps > 0: enriched["speed_label"] = "Lento"
        else: enriched["speed_label"] = "—"

    # ¿Es apto para la VRAM del usuario? Con margen de seguridad.
    # El SO, el escritorio y otras apps ya consumen algo de VRAM, así que
    # reservamos un colchón antes de declarar un modelo "apto".
    if user_vram > 0:
        SAFETY_MARGIN_GB = 1.5  # colchón para SO + otras apps
        usable_vram = user_vram - SAFETY_MARGIN_GB
        headroom = round(usable_vram - vram, 1)
        enriched["vram_headroom_gb"] = headroom
        enriched["safety_margin_gb"] = SAFETY_MARGIN_GB

        if vram <= usable_vram - 1.5:
            enriched["fits_status"] = "apto"          # holgado
        elif vram <= usable_vram:
            enriched["fits_status"] = "apto_justo"    # entra pero al límite
        else:
            enriched["fits_status"] = "no_apto"
        # Compat: booleano simple
        enriched["fits_in_vram"] = enriched["fits_status"] != "no_apto"

    return enriched


def get_catalog(query: str = "", quant: str = "Q4",
                user_bandwidth: float = 0, user_vram: float = 0) -> list[dict]:
    """Devuelve el catálogo filtrado y enriquecido con datos del hardware del usuario."""
    q = query.lower().strip()
    result = []
    for m in CATALOG:
        if q and q not in m["name"].lower() and q not in m["family"].lower() \
           and not any(q in t for t in m["tags"]) and not any(q in u.lower() for u in m["uses"]):
            continue
        result.append(enrich_model(m, quant, user_bandwidth, user_vram))
    return result
