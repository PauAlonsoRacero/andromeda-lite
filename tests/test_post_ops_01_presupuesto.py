"""POST-OPS-01: presupuesto compartido: prioridad interactiva, concurrencia, presión medida/desconocida, disco, liberación."""
import asyncio
import threading

from app.core import resource_budget as RB


def test_lo_interactivo_gana_y_el_fondo_se_reanuda():
    b = RB.ResourceBudget()
    with b.interactive():
        assert b.try_background("embed") is None and b.background_blocked("embed") == "interactivo_en_curso"
    lease = b.try_background("embed")
    assert lease is not None and b.active() == {"embed": 1}
    lease.release()
    lease.release()                                              # idempotente
    assert b.active() == {}


def test_tope_de_concurrencia_por_tipo():
    b = RB.ResourceBudget(limits={"embed": 2})
    a, c = b.try_background("embed"), b.try_background("embed")
    assert a and c and b.try_background("embed") is None
    assert b.background_blocked("embed") == "limite_de_concurrencia"
    assert b.try_background("index") is not None                  # otro tipo tiene su propio cupo


def test_metricas_no_disponibles_no_se_inventan():
    assert RB.ResourceBudget(snapshot=lambda: None).pressure() == {"level": "unknown", "reasons": ["metricas_no_disponibles"]}
    assert RB.ResourceBudget(snapshot=lambda: 1 / 0).pressure()["level"] == "unknown"            # un sensor roto no rompe
    s = {"cpu": {"total_pct": 99.0}, "mem": {"used_pct": 99.0}}
    b = RB.ResourceBudget(snapshot=lambda: s, thresholds={})
    assert b.pressure() == {"level": "unknown", "reasons": ["umbral_no_calibrado"]}               # sin umbral por plataforma no se pausa
    assert b.try_background("embed") is not None


def test_presion_alta_medida_pausa_el_fondo_y_se_recupera():
    s = {"cpu": {"total_pct": 95.0}, "mem": {"used_pct": 40.0}}
    b = RB.ResourceBudget(snapshot=lambda: s, thresholds={"cpu_pct": 90.0, "mem_pct": 90.0})
    assert b.pressure() == {"level": "high", "reasons": ["cpu_pct"]}
    assert b.try_background("embed") is None and b.background_blocked("embed") == "presion_alta"
    s["cpu"]["total_pct"] = 20.0
    assert b.pressure()["level"] == "ok" and b.try_background("embed") is not None


def test_disco_lleno_durante_indexacion():
    class U:
        free = 2 * RB.GIB
    assert RB.check_disk("/x", 512 * 1024 ** 2, usage=lambda p: U)["ok"] is True
    r = RB.check_disk("/x", int(1.5 * RB.GIB), usage=lambda p: U)
    assert r["ok"] is False and r["reason"] == "disco_insuficiente"
    r = RB.check_disk("/x", 10, usage=lambda p: (_ for _ in ()).throw(OSError("sin acceso")))
    assert r["ok"] is None and r["reason"] == "disco_no_medible"


def test_consulta_antes_de_operaciones_grandes():
    assert RB.needs_confirmation(10 * 1024 ** 2)["ask"] is False
    g = RB.needs_confirmation(3 * RB.GIB)
    assert g["ask"] is True and "3.0 GiB" in g["message"]
    assert RB.needs_confirmation(None)["ask"] is True


def test_varias_cancelaciones_simultaneas_liberan_todo_sin_perder_ninguna():
    b = RB.ResourceBudget(limits={"embed": 50})
    leases = [b.try_background("embed") for _ in range(40)]
    assert all(leases)
    hilos = [threading.Thread(target=b.cancel_background) for _ in range(4)] + [threading.Thread(target=ls.release) for ls in leases[:10]]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert b.active() == {} and b.cancel_background() == 0


def test_la_cancelacion_de_una_tarea_asyncio_libera_el_cupo():
    b = RB.ResourceBudget()

    async def trabajo():
        with b.try_background("embed"):
            await asyncio.sleep(10)

    async def main():
        t = asyncio.create_task(trabajo())
        await asyncio.sleep(0.05)
        assert b.active() == {"embed": 1}
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass
    asyncio.run(main())
    assert b.active() == {}


def test_el_reindexado_de_memoria_se_pausa_con_lo_interactivo_y_se_reanuda(tmp_path):
    from app.memory import store as S
    m = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")
    llamadas = []
    m._reindex = {}

    async def emb(texts, kind="document"):
        llamadas.append(len(texts))
        return [None for _ in texts]
    m.embed.embed_batch = emb
    try:
        asyncio.run(m.add_fact("hecho uno", decide=False))
        llamadas.clear()
        with RB.BUDGET.interactive():
            asyncio.run(m._backfill())
        assert llamadas == [] and m._reindex.get("paused") == "interactivo_en_curso"
        asyncio.run(m._backfill())
        assert llamadas and "paused" not in m._reindex
    finally:
        m.close()
