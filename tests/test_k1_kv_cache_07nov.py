"""Lote K1 (07/11/2026): caché KV por módulo, contexto que cabe y opciones de carga estables."""
import asyncio

import pytest

from app.context import kv_budget as kb
from app.context.numctx import choose_num_ctx
from app.inference.load_profile import LoadProfiles

LLAMA3_8B = {"general.architecture": "llama", "llama.block_count": 32, "llama.attention.head_count": 32,
             "llama.attention.head_count_kv": 8, "llama.embedding_length": 4096, "llama.context_length": 8192}


def test_i_llama3_8b_da_131072_bytes_por_token():
    b, capas, ventana = kb.declared_bytes_per_token(LLAMA3_8B)
    assert b == 131_072 and capas == 32 and ventana is None
    assert b * 8192 == 1024 ** 3                                  # 1 GiB a 8.192 tokens


def test_ii_ventana_deslizante_y_claves_explicitas():
    info = {"general.architecture": "gemma3", "gemma3.block_count": 62, "gemma3.attention.head_count": 32,
            "gemma3.attention.head_count_kv": 16, "gemma3.attention.key_length": 128, "gemma3.attention.value_length": 128,
            "gemma3.attention.sliding_window": 1024}
    b, capas, ventana = kb.declared_bytes_per_token(info)
    # 07/11 medido en el M4 Max de Pau: 78,2 MiB/1k. Solo crecen las 10 capas globales (1 de cada 6) → 78,1 MiB/1k.
    assert b == 10 * 16 * 256 * 2 and ventana == 1024
    assert abs(b * 1000 / 1024 ** 2 - 78.25) / 78.25 < 0.02


def test_ii_cabezas_kv_por_capa():
    info = {"general.architecture": "x", "x.block_count": 3, "x.attention.head_count": 8,
            "x.attention.head_count_kv": [2, 4, 2], "x.attention.key_length": 64, "x.attention.value_length": 64}
    assert kb.declared_bytes_per_token(info)[0] == 8 * 128 * 2


def test_iii_modelo_fuera_de_toda_tabla():
    info = {"general.architecture": "inventado", "inventado.block_count": 10, "inventado.attention.head_count": 10,
            "inventado.embedding_length": 1000}
    assert kb.declared_bytes_per_token(info)[0] == 10 * 10 * 200 * 2


def test_iv_sin_campos_no_cambia_nada():
    assert kb.declared_bytes_per_token({})[0] is None
    assert kb.fit_ctx(37.4, 20.0, None) is None
    assert choose_num_ctx("m", 48.0, None, None).num_ctx == choose_num_ctx("m", 48.0).num_ctx


def test_v_nunca_supera_max_ctx_ni_la_memoria():
    cabe = kb.fit_ctx(37.4, 22.2, 131_072)                        # 13,7 GiB libres → ~112k tokens
    assert cabe % 1024 == 0 and cabe * 131_072 <= (37.4 - 22.2 - kb.MARGEN_GIB) * 1024 ** 3
    pocas = kb.fit_ctx(24.0, 22.2, 400_000)                      # casi sin sitio
    assert pocas == kb.MINIMO
    c = choose_num_ctx("m", 48.0, 8192, 4096)
    assert c.num_ctx == 4096 and any("caché KV" in a for a in c.warnings)
    assert choose_num_ctx("m", 48.0, 8192, 1_000_000).num_ctx == 8192      # solo recorta, nunca sube


def test_la_medida_prevalece_solo_si_es_menor(monkeypatch):
    """Una KV real MENOR que la f16 declarada es posible (servidor con q8_0/q4_0) → manda la medida.
    Una MAYOR es ruido de la medida (qwen3:14b 07/11: memory_profile 225 MiB/1k, medida limpia 159, declarado 156)."""
    from app.core import memory_profile
    monkeypatch.setattr(memory_profile, "slope_gib_per_1k", lambda name, digest=None: 0.25)   # 0,25 GiB/1k ≈ 268.435 B/token
    k = kb.kv_info("m", LLAMA3_8B)
    assert k.origen == "declarado" and k.bytes_per_token == 131_072 and k.medido == int(0.25 * 1024 ** 3 / 1000)
    monkeypatch.setattr(memory_profile, "slope_gib_per_1k", lambda name, digest=None: 131_072 / 2 * 1000 / 1024 ** 3)  # q8_0
    k = kb.kv_info("m", LLAMA3_8B)
    assert k.origen == "medido" and k.bytes_per_token < 131_072
    monkeypatch.setattr(memory_profile, "slope_gib_per_1k", lambda name, digest=None: 131_072 * 1000 / 1024 ** 3 * 1.05)
    assert kb.kv_info("m", LLAMA3_8B).origen == "declarado"      # dentro del 15 %: lo declarado


def test_model_budget_con_tags_y_show():
    kb.clear_cache()

    async def show(url, name):
        return {"model_info": LLAMA3_8B}

    async def tags(url):
        return {"models": [{"name": "llama3:8b", "size": 5 * 1024 ** 3, "digest": "d1"}]}
    b = asyncio.run(kb.model_budget("http://x", "llama3:8b", 16.0, fetch_show=show, fetch_tags=tags))
    assert b["kv"].bytes_per_token == 131_072 and b["max_ctx"] == 8192 and b["cabe_ctx"] == 8192   # cabe más, pero el modelo admite 8k
    kb.clear_cache()


def test_perfil_tope_kv_y_opciones_de_carga_estables():
    p = LoadProfiles()
    p.set_cap("m", 8192)
    o, _ = p.apply("m", {"num_ctx": 16384, "num_batch": 2048, "num_thread": 12})
    assert o["num_ctx"] == 8192 and o["num_batch"] == 2048
    o2, _ = p.apply("m", {"num_ctx": 4096, "temperature": 0})                 # auxiliar: sin opciones de carga
    assert o2["num_ctx"] == 8192 and o2["num_batch"] == 2048 and o2["num_thread"] == 12 and o2["temperature"] == 0
    o3, _ = p.apply("m", {"num_ctx": 8192, "num_batch": 512})                 # otra ruta con otro lote → el del perfil
    assert o3["num_batch"] == 2048


def test_bajar_el_tope_baja_el_perfil():
    p = LoadProfiles()
    p.apply("m", {"num_ctx": 16384})
    p.set_cap("m", 6144)
    assert p.apply("m", {})[0]["num_ctx"] == 6144


@pytest.mark.parametrize("ruta", ["/api/models/kv"])
def test_endpoint_kv(ruta, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routes import models
    kb.clear_cache()

    async def fake(base, model, pres, **k):
        return {"kv": kb.KvInfo(131_072, "declarado", 131_072), "peso_gib": 5.0, "max_ctx": 8192, "cabe_ctx": 8192, "presupuesto": pres}
    monkeypatch.setattr(kb, "model_budget", fake)
    app = FastAPI()
    app.include_router(models.router, prefix="/api/models")
    r = TestClient(app).get(ruta, params={"model": "llama3:8b"})
    assert r.status_code == 200 and r.json()["mib_por_1000_tokens"] == 125.0 and r.json()["cabe_ctx"] == 8192
