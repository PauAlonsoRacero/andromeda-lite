"""A1 (ART2-005/020/021/027): concurrencia, ciclo de vida, historial por deltas, agrupación y assets. Temporales, sin red."""
import base64
import json
import os
import threading

import pytest

from app.artifacts import index as ix
from app.artifacts import lifecycle as life
from app.artifacts.store import ArtifactError, ArtifactStore, NotFound

EMPTY = {"title": "T", "blocks": [{"type": "paragraph", "text": "x"}]}
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 64


@pytest.fixture
def d(tmp_path):
    return tmp_path / "art"


def _doc(st, n=16):
    a = st.create("docs", "x", {"title": "T", "blocks": [{"type": "paragraph", "text": str(i)} for i in range(n)]})
    return a["id"]


# ── ART2-005 ──
def test_carrera_n_parches_con_la_misma_base_dan_n_revisiones_o_conflictos(d):
    aid = _doc(ArtifactStore(d))
    res, N = [], 16

    def w(i):
        try:
            ArtifactStore(d).patch(aid, 1, [{"op": "set", "path": f"/blocks/{i}/text", "value": f"n{i}"}], actor="t")   # instancia por llamada, como tools.store()
            res.append("ok")
        except Exception as exc:  # noqa: BLE001
            res.append(type(exc).__name__)
    ts = [threading.Thread(target=w, args=(i,)) for i in range(N)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    st = ArtifactStore(d)
    art = st.get(aid)
    assert res.count("ok") == N and art["revision"] == 1 + N
    assert all(b["text"] == f"n{i}" for i, b in enumerate(art["content"]["blocks"]))
    assert len(list((d / aid / "history").iterdir())) == 1 + N
    for r in range(1, 2 + N):
        assert st.revision_content(aid, r)


def test_la_fila_de_historial_confirmada_no_se_reescribe(d):
    st = ArtifactStore(d)
    aid = _doc(st)
    with pytest.raises(ArtifactError):
        st._write_row(aid, 1, {"revision": 1}, 1)           # noqa: SLF001
    assert "content" in st._raw_row(aid, 1)                  # noqa: SLF001


def test_bloqueo_por_fichero_fuera_de_la_carpeta_del_artefacto(d):
    st = ArtifactStore(d)
    aid = _doc(st)
    assert (d / "_locks" / f"{aid}.lock").exists() and not (d / aid / ".lock").exists()
    st.trash(aid)                                            # se puede mover con el bloqueo ya creado
    assert not st.list()


# ── ART2-027 ──
def test_deltas_roundtrip_y_cadena_acotada(d):
    st = ArtifactStore(d)
    aid = _doc(st, 40)
    for i in range(120):
        st.patch(aid, i + 1, [{"op": "set", "path": f"/blocks/{i % 40}/text", "value": f"v{i}"}], actor="user")
    snaps = [r for r in range(1, 122) if "content" in st._raw_row(aid, r)]       # noqa: SLF001
    assert 1 in snaps and 2 < len(snaps) < 10 and max(b - a for a, b in zip(snaps, snaps[1:], strict=False)) <= life.SNAP_EVERY
    exp = {}
    cur = st.get(aid)["content"]
    for r in (1, 2, 50, 51, 121):
        c = st.revision_content(aid, r)
        assert c["blocks"][0]["text"] and c["title"] == "T"
    assert st.revision_content(aid, 121) == cur and exp == {}
    assert st.history(aid)[-1]["revision"] == 121


def test_historial_viejo_con_instantaneas_se_lee_y_expand_history_revierte(d):
    st = ArtifactStore(d)
    aid = _doc(st)
    for i in range(5):
        st.patch(aid, i + 1, [{"op": "set", "path": "/blocks/0/text", "value": f"v{i}"}], actor="user")
    deltas = [r for r in range(1, 7) if "content" not in st._raw_row(aid, r)]    # noqa: SLF001
    assert deltas
    before = [st.revision_content(aid, r) for r in range(1, 7)]
    assert st.expand_history(aid) == len(deltas)
    assert all("content" in st._raw_row(aid, r) for r in range(1, 7))            # noqa: SLF001
    assert [st.revision_content(aid, r) for r in range(1, 7)] == before


def test_100_ediciones_del_mismo_campo_agrupadas_una_revision_visible(d):
    st = ArtifactStore(d)
    aid = _doc(st)
    for i in range(100):
        st.patch(aid, 1 + i, [{"op": "set", "path": "/blocks/0/text", "value": "a" * (i + 1)}], actor="user", coalesce=True)
    h = st.history(aid)
    assert [r["revision"] for r in h] == [1, 2] and h[1]["edits"] == 100 and h[1]["last"] == 101
    assert len(st.history(aid, all_revisions=True)) == 101           # nada se pierde: cada revisión sigue existiendo
    assert st.revision_content(aid, 60)["blocks"][0]["text"] == "a" * 59
    other = st.patch(aid, 101, [{"op": "set", "path": "/blocks/1/text", "value": "x"}], actor="agent", coalesce=True)
    assert other["revision"] == 102 and st.history(aid)[-1]["revision"] == 102       # otro actor no se agrupa


def test_sin_coalesce_cada_edicion_es_una_revision(d):
    st = ArtifactStore(d)
    aid = _doc(st)
    for i in range(5):
        st.patch(aid, 1 + i, [{"op": "set", "path": "/blocks/0/text", "value": str(i)}], actor="user")
    assert len(st.history(aid)) == 6


def test_medicion_espacio_historial_100_ediciones_contenido_grande(d):
    st = ArtifactStore(d)
    a = st.create("docs", "g", {"title": "T", "blocks": [{"type": "paragraph", "text": "p" * 2000} for _ in range(100)]})     # ~200 KB
    for i in range(100):
        st.patch(a["id"], 1 + i, [{"op": "set", "path": "/blocks/0/text", "value": "q" * (i + 1)}], actor="user")
    hist = sum(f.stat().st_size for f in (d / a["id"] / "history").iterdir())
    antes = 101 * len(json.dumps(st.get(a["id"])["content"]))        # formato anterior: una instantánea completa por revisión
    assert hist < antes / 10, (hist, antes)
    print(f"MEDICION N=100 contenido~200KB historial_antes={antes} historial_despues={hist}")


# ── ART2-020 ──
def test_listar_no_abre_contenidos_y_el_indice_se_regenera(d):
    st = ArtifactStore(d)
    ids = [st.create("docs", f"t{i}", EMPTY)["id"] for i in range(30)]
    assert len(st.list()) == 30
    ix.STATS["reads"] = 0
    assert len(st.list()) == 30 and ix.STATS["reads"] == 0
    st.patch(ids[0], 1, [{"op": "add", "path": "/blocks/-", "value": {"type": "paragraph", "text": "n"}}], actor="user")
    assert next(x for x in st.list() if x["id"] == ids[0])["revision"] == 2 and ix.STATS["reads"] == 1
    (d / "_index.json").write_text("{basura", encoding="utf-8")
    assert len(st.list()) == 30
    os.remove(d / "_index.json")
    assert st.rebuild_index() == 30


def test_project_id_opcional_filtra_y_se_valida(d):
    st = ArtifactStore(d)
    a = st.create("docs", "a", EMPTY, project_id="p1")
    b = st.create("docs", "b", EMPTY)
    assert [x["id"] for x in st.list("p1")] == [a["id"]] and [x["id"] for x in st.list(unassigned=True)] == [b["id"]]
    assert "project_id" not in st.list(unassigned=True)[0]
    st.set_project(b["id"], "p2")
    assert st.list("p2")[0]["project_id"] == "p2"
    with pytest.raises(ArtifactError):
        st.create("docs", "c", EMPTY, project_id="../x")


def test_papelera_restaurar_purgar_retencion_y_borrado_completo(d):
    st = ArtifactStore(d)
    a = st.create("docs", "a", EMPTY)["id"]
    st.add_asset(a, "l.png", PNG)
    st.save_data_cache(a, {"widgets": []})
    st.trash(a)
    assert st.list() == [] and st.trash_list()[0]["id"] == a
    r = st.trash_restore(a)
    assert r["restored"] and st.get(a)["assets"] and st.history(a)
    st.trash(a)
    with pytest.raises(ArtifactError):
        st.trash_purge()
    old = d / "_papelera" / f"{a}-1000"
    next((d / "_papelera").iterdir()).rename(old)
    out = st.trash_purge(older_than_days=30)
    assert out["purged"] == [a] and out["bytes"] > 0 and not old.exists()
    b = st.create("docs", "b", EMPTY)["id"]
    st.add_asset(b, "l.png", PNG)
    out = st.delete_permanently(b)
    assert out["count"] == 1 and not (d / b).exists() and not st.trash_list() and not any((d / "_papelera").iterdir())
    with pytest.raises(NotFound):
        st.trash_restore(b)


# ── ART2-021 ──
SVG_OK = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect x="0" y="0" width="5" height="5" fill="#f00"/><text x="1" y="2">one = 1</text></svg>'


@pytest.mark.parametrize("bad", [
    b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg" onload="x()"></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><image href="http://evil/x.png"/></svg>',
    b'<!DOCTYPE svg [<!ENTITY a "b">]><svg xmlns="http://www.w3.org/2000/svg">&a;</svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject/></svg>',
    b"\xff\xfe<svg/>",
])
def test_svg_con_scripts_o_recursos_externos_se_rechaza(d, bad):
    st = ArtifactStore(d)
    a = st.create("docs", "a", EMPTY)["id"]
    with pytest.raises(ArtifactError):
        st.add_asset(a, "x.svg", bad)
    assert st.get(a)["assets"] == []


def test_svg_limpio_pdf_y_xlsx_con_firma(d):
    st = ArtifactStore(d)
    a = st.create("docs", "a", EMPTY)["id"]
    assert st.add_asset(a, "logo.svg", SVG_OK)["mime"] == "image/svg+xml"
    assert st.add_asset(a, "f.pdf", b"%PDF-1.4 x")["mime"] == "application/pdf"
    assert st.add_asset(a, "h.xlsx", b"PK\x03\x04zz")["mime"].endswith("sheet")
    for n, b in (("g.pdf", b"nada"), ("g.xlsx", b"nada")):
        with pytest.raises(ArtifactError):
            st.add_asset(a, n, b)


def test_mismo_logo_diez_veces_ocupa_una_vez_y_cuotas(d):
    st = ArtifactStore(d)
    a = st.create("docs", "a", EMPTY)["id"]
    for i in range(10):
        st.add_asset(a, f"logo{i}.png", PNG)
    meta = st.get(a)["assets"]
    assert len(meta) == 10 and sum(1 for m in meta if m.get("dedup_of")) == 9
    inodes = {(d / a / "assets" / m["name"]).stat().st_ino for m in meta}
    assert len(inodes) == 1 or os.name == "nt"
    assert ix.unique_bytes(st.get(a)) == len(PNG)
    assert all(st.asset_verified(a, m["name"])[2] for m in meta)
    st.add_asset(a, "logo0.png", PNG + b"otro")                    # reemplazar uno no toca a los demás
    assert st.asset_verified(a, "logo1.png")[2] and st.asset_verified(a, "logo0.png")[2]
    with pytest.raises(ArtifactError):
        for i in range(60):
            st.add_asset(a, f"u{i}.png", PNG + bytes([i]))


def test_cuota_por_proyecto(d, monkeypatch):
    from app.artifacts import assets as A
    monkeypatch.setattr(A, "MAX_PROJECT_BYTES", 300)
    st = ArtifactStore(d)
    a = st.create("docs", "a", EMPTY, project_id="p")["id"]
    b = st.create("docs", "b", EMPTY, project_id="p")["id"]
    st.add_asset(a, "a.png", b"\x89PNG" + b"1" * 200)
    with pytest.raises(ArtifactError):
        st.add_asset(b, "b.png", b"\x89PNG" + b"2" * 200)
    with pytest.raises(ArtifactError):                             # los mismos bytes en OTRO artefacto cuentan para el proyecto
        st.add_asset(b, "b2.png", b"\x89PNG" + b"1" * 200)
    st.add_asset(b, "b3.png", b"\x89PNG" + b"3" * 50)
