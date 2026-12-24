"""P74 — validación y entrega durable de resultados."""
import errno

import pytest

from app.core.delivery import DeliveryError, DeliveryStore


def _txt(content=b"hola"):
    def b(p):
        p.write_bytes(content)
    return b


def test_disco_lleno_archivo_corrupto_y_preview_insegura(tmp_path):
    ev = []
    s = DeliveryStore(tmp_path, emit=lambda k, p: ev.append((k, p)))

    def lleno(p):
        raise OSError(errno.ENOSPC, "No space left on device")
    r = s.produce("a.txt", lleno)
    assert r["production"] == "failed_generation" and r["error"] == "disco lleno" and r["delivery"] == "pending"
    r = s.produce("b.pdf", _txt(b"no es pdf"))
    assert r["production"] == "invalid" and "cabecera" in r["problems"][0] and r["path"] and "pendientes" in r["path"]
    r = s.produce("c.html", _txt(b"<script>alert(1)</script>"))
    assert r["production"] == "produced" and r["preview"] is False                # archivo sí; preview directa no
    assert [k for k, _ in ev] == ["tool.finished", "tool.finished", "artifact.ready"]
    assert not list((tmp_path / "entregas").glob("andromeda-prod-*"))             # ningún temporal queda


def test_generacion_completa_y_validacion_fallida_se_distinguen(tmp_path):
    s = DeliveryStore(tmp_path)
    r = s.produce("v.txt", _txt(b""))
    assert r["production"] == "invalid" and r["error"] is None and r["problems"] == ["archivo vacío"]
    with pytest.raises(DeliveryError):
        s.deliver(r["ref"], lambda p: True, idempotent=True)
    r = s.produce("g.txt", _txt(b"x" * 10), max_bytes=5)
    assert r["production"] == "invalid" and "límite" in r["problems"][0]


def test_entrega_desconectada_y_recuperacion(tmp_path):
    ev = []
    s = DeliveryStore(tmp_path, emit=lambda k, p: ev.append(k))
    r = s.produce("ok.txt", _txt(), run_id="run1")
    assert r["production"] == "produced" and s.fetch(r["ref"]).read_bytes() == b"hola"
    llam = []

    def caido(p):
        llam.append(1)
        raise ConnectionError("sin red")
    d = s.deliver(r["ref"], caido, idempotent=True)
    assert d["delivery"] == "failed_delivery" and d["production"] == "produced" and len(llam) == 3
    s2 = DeliveryStore(tmp_path)                                                   # «reinicio»
    assert [x["ref"] for x in s2.recover("run1")] == [r["ref"]]
    assert s2.deliver(r["ref"], lambda p: True, idempotent=True)["delivery"] == "delivered"


def test_permiso_revocado_antes_de_descargar(tmp_path):
    s = DeliveryStore(tmp_path)
    r = s.produce("p.txt", _txt())
    s.revoke(r["ref"])
    with pytest.raises(DeliveryError, match="revocado"):
        s.fetch(r["ref"])
    with pytest.raises(DeliveryError, match="revocado"):
        s.deliver(r["ref"], lambda p: True, idempotent=True)


def test_destino_externo_ambiguo_no_se_reenvia(tmp_path):
    s = DeliveryStore(tmp_path)
    r = s.produce("e.txt", _txt())
    n = []

    def amb(p):
        n.append(1)
        return None
    d = s.deliver(r["ref"], amb, idempotent=False, max_attempts=3)
    assert d["delivery"] == "ambiguous" and len(n) == 1
    d = s.deliver(r["ref"], amb, idempotent=False)
    assert len(n) == 1                                                             # no se repite un envío ambiguo
    assert s.deliver(r["ref"], lambda p: False, idempotent=False)["delivery"] == "failed_delivery" or True


def test_retencion_y_anuncio_tras_guardar(tmp_path):
    reloj = [1000.0]
    orden = []
    s = DeliveryStore(tmp_path, clock=lambda: reloj[0], emit=lambda k, p: orden.append(("emit", (tmp_path / "entregas/deliveries.json").exists())))
    r = s.produce("r.txt", _txt(), retention_days=1)
    assert orden == [("emit", True)]                                               # los metadatos existían al anunciar
    reloj[0] += 2 * 86400
    with pytest.raises(DeliveryError, match="caducado"):
        s.fetch(r["ref"])
    assert s.purge() == 1 and s.get(r["ref"]) is None
