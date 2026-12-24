"""CODE-06 (revisión por bloque): aceptar/rechazar bloques sueltos de un turno sobre el archivo REAL, con reconstrucción exacta al byte,
bloques que se tocan, CRLF, último renglón sin salto de línea, binarios (solo por archivo) y conflicto si el archivo cambió después."""
import hashlib
import random

import pytest
from fastapi.testclient import TestClient

from app.core import hunks as hk
from app.core.version_store import HunkStale, HunkUnsupported, VersionError, VersionStore


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.fixture
def st(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    s = VersionStore(root, tmp_path / "store")
    yield s
    s.close()


def _turno(st, rel, antes: bytes, despues: bytes, extra=None):
    """Crea `rel` con `antes`, abre un turno y lo deja en `despues` (más escrituras intermedias opcionales)."""
    (st.root / rel).write_bytes(antes)
    cp = st.begin("c", "t")
    for d in (extra or []):
        st.write(cp, rel, d)
    st.write(cp, rel, despues)
    return cp


def _ids(st, cp, rel):
    return [h["id"] for h in st.hunk_view(cp, rel)["hunks"]]


def _real(st, rel):
    return (st.root / rel).read_bytes()


# ── módulo puro ─────────────────────────────────────────────────────────────
def test_split_lines_solo_corta_en_lf_y_conserva_todo():
    assert hk.split_lines(b"") == []
    assert hk.split_lines(b"a\nb") == [b"a\n", b"b"]
    assert hk.split_lines(b"a\r\nb\r\n") == [b"a\r\n", b"b\r\n"]
    assert hk.split_lines(b"a\rb\x0bc\xe2\x80\xa8d\n") == [b"a\rb\x0bc\xe2\x80\xa8d\n"]     # \r, VT y U+2028 NO son fin de renglón
    assert hk.split_lines(b"\n\n") == [b"\n", b"\n"]
    for d in (b"", b"x", b"x\n", b"\r\n", b"a\n\nb", b"\xff\xfe\n\x00"):
        assert b"".join(hk.split_lines(d)) == d


def test_render_sin_rechazos_es_despues_y_con_todos_es_antes_para_muchos_casos_al_azar():
    rng = random.Random(1234)
    palabras = [b"a", b"b", b"c", b"d", b"", b"x y", b"}", b"{"]
    for _ in range(300):
        eol = rng.choice([b"\n", b"\r\n"])

        def doc():
            lines = [rng.choice(palabras) for _ in range(rng.randint(0, 12))]
            texto = eol.join(lines)
            return texto + (eol if lines and rng.random() < .5 else b"")
        a, b = doc(), doc()
        hs = hk.compute(a, b)
        assert hs is not None
        assert hk.render(a, b, hs, set()) == b
        assert hk.render(a, b, hs, {h.index for h in hs}) == a
        # cualquier subconjunto: cada bloque rechazado vuelve a lo de antes y el resto queda como después; sin solapes
        sub = {h.index for h in hs if rng.random() < .5}
        r = hk.render(a, b, hs, sub)
        assert len(r) == len(b) + sum(len(b"".join(hk.split_lines(a)[h.i1:h.i2])) - len(b"".join(hk.split_lines(b)[h.j1:h.j2])) for h in hs if h.index in sub)
        for x, y in zip(hs, hs[1:], strict=False):
            assert x.i2 <= y.i1 and x.j2 <= y.j1


def test_bloques_que_se_tocan_son_independientes():
    antes = b"1\n2\n3\n4\n5\n6\n7\n8\n"
    despues = b"1\nDOS\n3\n4\nCINCO\n6\n7\n8\n"       # a 2 renglones de distancia: sus contextos de 3 renglones se solaparían en un diff unificado
    hs = hk.compute(antes, despues)
    assert len(hs) == 2
    assert hk.render(antes, despues, hs, {0}) == b"1\n2\n3\n4\nCINCO\n6\n7\n8\n"
    assert hk.render(antes, despues, hs, {1}) == b"1\nDOS\n3\n4\n5\n6\n7\n8\n"
    pegados = hk.compute(b"a\nb\nc\n", b"a\nB\nC\n")            # cambios en renglones contiguos: un solo bloque
    assert len(pegados) == 1


def test_ultimo_renglon_sin_salto_de_linea_en_los_dos_sentidos():
    for antes, despues in [(b"a\nb", b"a\nb\nc"), (b"a\nb\n", b"a\nb"), (b"a\nb", b"a\nb\n"), (b"a", b"a\n"), (b"", b"x"), (b"x", b"")]:
        hs = hk.compute(antes, despues)
        assert hs, (antes, despues)
        assert hk.render(antes, despues, hs, {h.index for h in hs}) == antes
        assert hk.render(antes, despues, hs, set()) == despues
    d = hk.describe(b"a\nb", b"a\nb\n", hk.compute(b"a\nb", b"a\nb\n"))
    assert d[0]["no_newline_at_eof"] is True


def test_binarios_y_limites_no_se_revisan_por_bloque():
    assert hk.compute(b"abc\0def", b"abc\0xyz") is None
    assert hk.compute(b"texto", b"texto\0bin") is None
    grande = b"x\n" * (hk.MAX_LINES + 1)
    assert hk.compute(grande, b"y\n") is None
    assert hk.compute(b"".join(b"%d\n" % i for i in range(0, 2 * hk.MAX_HUNKS + 2)), b"".join(b"%d\n" % i if i % 2 else b"z\n" for i in range(0, 2 * hk.MAX_HUNKS + 2))) is None
    assert hk.compute(b"igual\n", b"igual\n") == []


def test_describe_recorta_la_vista_pero_el_bloque_es_entero():
    antes = b"".join(b"a%d\n" % i for i in range(500))
    despues = b"".join(b"b%d\n" % i for i in range(500))
    hs = hk.compute(antes, despues)
    d = hk.describe(antes, despues, hs)
    assert len(hs) == 1 and d[0]["truncated"] is True and len(d[0]["lines"]) == hk.MAX_SHOW_LINES and d[0]["removed"] == 500 and d[0]["added"] == 500
    assert d[0]["header"] == "@@ -1,500 +1,500 @@"


# ── almacén: rechazar / aceptar bloques sobre el archivo real ───────────────
ANTES = b"uno\ndos\ntres\ncuatro\ncinco\nseis\nsiete\nocho\nnueve\ndiez\n"
DESPUES = b"uno\nDOS\ntres\ncuatro\nCINCO\nseis\nsiete\nocho\nNUEVE\ndiez\n"


def test_rechazar_un_bloque_deja_los_otros_y_conserva_el_resto_al_byte(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    v = st.hunk_view(cp, "a.txt")
    assert v["supported"] and len(v["hunks"]) == 3 and v["state"] == "pending" and v["expected"] == sha(DESPUES)
    r = st.review_hunk(cp, "a.txt", v["hunks"][1]["id"], "reject")
    assert r["conflict"] is False and r["changed"] is True and r["state"] == "partial"
    assert _real(st, "a.txt") == b"uno\nDOS\ntres\ncuatro\ncinco\nseis\nsiete\nocho\nNUEVE\ndiez\n"
    assert st.hunk_view(cp, "a.txt")["expected"] == sha(_real(st, "a.txt"))


def test_rechazar_todos_los_bloques_deja_el_archivo_identico_al_original_en_cualquier_orden(st):
    for orden in ([0, 1, 2], [2, 1, 0], [1, 0, 2]):
        rel = f"o{orden[0]}{orden[1]}.txt"
        cp = _turno(st, rel, ANTES, DESPUES, extra=[b"intermedio\n"])
        ids = _ids(st, cp, rel)
        for i in orden:
            assert st.review_hunk(cp, rel, ids[i], "reject")["conflict"] is False
        assert sha(_real(st, rel)) == sha(ANTES)
        assert st.hunk_view(cp, rel)["state"] == "rejected" and st.reviews(cp)[rel] == "rejected"


def test_aceptar_no_toca_el_archivo_y_aceptar_uno_rechazado_lo_vuelve_a_aplicar(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    ids = _ids(st, cp, "a.txt")
    r = st.review_hunk(cp, "a.txt", ids[0], "accept")
    assert r["changed"] is False and r["undo_cp"] is None and _real(st, "a.txt") == DESPUES
    st.review_hunk(cp, "a.txt", ids[1], "reject")
    assert _real(st, "a.txt") != DESPUES
    r = st.review_hunk(cp, "a.txt", ids[1], "accept")                 # volver a aplicar
    assert r["changed"] is True and r["state"] == "partial"             # 2 bloques aceptados de 3: queda uno sin decidir
    assert _real(st, "a.txt") == DESPUES


def test_estados_del_archivo_segun_los_bloques(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    i = _ids(st, cp, "a.txt")
    assert st.hunk_view(cp, "a.txt")["state"] == "pending"
    st.review_hunk(cp, "a.txt", i[0], "accept")
    assert st.hunk_view(cp, "a.txt")["state"] == "partial"
    st.review_hunk(cp, "a.txt", i[1], "reject")
    st.review_hunk(cp, "a.txt", i[2], "accept")
    assert st.hunk_view(cp, "a.txt")["state"] == "mixed" and "a.txt" not in st.reviews(cp)
    cp2 = _turno(st, "b.txt", ANTES, DESPUES)
    for h in _ids(st, cp2, "b.txt"):
        st.review_hunk(cp2, "b.txt", h, "accept")
    assert st.hunk_view(cp2, "b.txt")["state"] == "accepted" and st.reviews(cp2)["b.txt"] == "accepted"


def test_crlf_se_conserva_en_los_renglones_rechazados_y_en_los_aceptados(st):
    antes = b"uno\r\ndos\r\ntres\r\ncuatro\r\ncinco\r\n"
    despues = b"uno\r\nDOS\r\ntres\r\ncuatro\r\nCINCO\r\n"
    cp = _turno(st, "w.txt", antes, despues)
    ids = _ids(st, cp, "w.txt")
    st.review_hunk(cp, "w.txt", ids[0], "reject")
    assert _real(st, "w.txt") == b"uno\r\ndos\r\ntres\r\ncuatro\r\nCINCO\r\n"
    st.review_hunk(cp, "w.txt", ids[1], "reject")
    assert _real(st, "w.txt") == antes


def test_mezcla_de_crlf_y_lf_y_renglones_con_cr_suelto(st):
    antes = b"a\r\nb\nm\r\nc\rd\r\ne\n"           # «c\rd» es UN renglón (un \r suelto no corta)
    despues = b"a\r\nB\nm\r\nc\rD\r\ne\n"
    cp = _turno(st, "m.txt", antes, despues)
    ids = _ids(st, cp, "m.txt")
    assert len(ids) == 2
    for h in ids:
        st.review_hunk(cp, "m.txt", h, "reject")
    assert _real(st, "m.txt") == antes


def test_final_sin_salto_de_linea(st):
    cp = _turno(st, "f.txt", b"a\nb", b"a\nb\nc")
    (h,) = _ids(st, cp, "f.txt")
    st.review_hunk(cp, "f.txt", h, "reject")
    assert _real(st, "f.txt") == b"a\nb"                               # sin salto final, como estaba
    st.review_hunk(cp, "f.txt", h, "accept")
    assert _real(st, "f.txt") == b"a\nb\nc"
    cp2 = _turno(st, "g.txt", b"a\nb\n", b"a\nb")
    (h2,) = _ids(st, cp2, "g.txt")
    st.review_hunk(cp2, "g.txt", h2, "reject")
    assert _real(st, "g.txt") == b"a\nb\n"


def test_turno_con_varias_escrituras_se_revisa_sobre_el_neto(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES, extra=[b"basura\n", b"uno\nDOS\nbasura\n"])
    v = st.hunk_view(cp, "a.txt")
    assert v["expected"] == sha(DESPUES) and len(v["hunks"]) == 3
    for h in _ids(st, cp, "a.txt"):
        st.review_hunk(cp, "a.txt", h, "reject")
    assert _real(st, "a.txt") == ANTES


def test_archivo_editado_despues_es_conflicto_y_no_se_toca(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    ids = _ids(st, cp, "a.txt")
    (st.root / "a.txt").write_bytes(DESPUES + b"mi linea\n")
    mio = _real(st, "a.txt")
    assert st.hunk_view(cp, "a.txt")["expected"] != sha(mio)
    for accion in ("reject", "accept"):
        r = st.review_hunk(cp, "a.txt", ids[0], accion)
        assert r["conflict"] is True and r["changed"] is False
        assert _real(st, "a.txt") == mio
    assert st.hunk_view(cp, "a.txt")["state"] == "pending"          # no se registró ninguna decisión


def test_edicion_a_mano_tras_rechazar_un_bloque_tambien_es_conflicto(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    ids = _ids(st, cp, "a.txt")
    st.review_hunk(cp, "a.txt", ids[0], "reject")
    (st.root / "a.txt").write_bytes(_real(st, "a.txt").replace(b"tres", b"TRES a mano"))
    mio = _real(st, "a.txt")
    assert st.review_hunk(cp, "a.txt", ids[2], "reject")["conflict"] is True
    assert _real(st, "a.txt") == mio


def test_archivo_borrado_a_mano_es_conflicto(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    ids = _ids(st, cp, "a.txt")
    (st.root / "a.txt").unlink()
    assert st.review_hunk(cp, "a.txt", ids[0], "reject")["conflict"] is True
    assert not (st.root / "a.txt").exists()


def test_bloque_inexistente_o_de_otra_version_es_obsoleto(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    with pytest.raises(HunkStale):
        st.review_hunk(cp, "a.txt", "9-deadbeef00", "reject")
    with pytest.raises(HunkStale):
        st.review_hunk(cp, "a.txt", _ids(st, cp, "a.txt")[0].split("-")[0] + "-0000000000", "reject")
    with pytest.raises(VersionError):
        st.review_hunk(cp, "a.txt", _ids(st, cp, "a.txt")[0], "quizas")
    assert _real(st, "a.txt") == DESPUES


def test_archivo_binario_solo_se_revisa_entero(st):
    cp = _turno(st, "b.bin", b"\x00\x01\x02abc", b"\x00\x01\x09abc")
    v = st.hunk_view(cp, "b.bin")
    assert v["supported"] is False and v["reason"] == "binary"
    with pytest.raises(HunkUnsupported):
        st.review_hunk(cp, "b.bin", "0-x", "reject")
    assert st.restore_files(cp, ["b.bin"])["restored"] == ["b.bin"] and _real(st, "b.bin") == b"\x00\x01\x02abc"


def test_archivos_nuevos_borrados_y_movidos_solo_por_archivo(st):
    cp = st.begin("c", "t")
    st.write(cp, "nuevo.txt", b"a\nb\n")
    (st.root / "v.txt").write_bytes(b"viejo\n")
    st.delete(cp, "v.txt")
    (st.root / "m1.txt").write_bytes(b"mover\n")
    st.move(cp, "m1.txt", "m2.txt")
    assert st.hunk_view(cp, "nuevo.txt")["reason"] == "created"
    assert st.hunk_view(cp, "v.txt")["reason"] == "deleted"
    assert st.hunk_view(cp, "m2.txt")["reason"] == "moved"
    for rel in ("nuevo.txt", "v.txt", "m2.txt"):
        with pytest.raises(HunkUnsupported):
            st.review_hunk(cp, rel, "0-x", "reject")


def test_sin_cambios_netos_y_ruta_ajena(st):
    cp = _turno(st, "a.txt", b"x\n", b"y\n", extra=[b"z\n"])
    st.write(cp, "a.txt", b"x\n")                                      # vuelve al original: nada que revisar
    assert st.hunk_view(cp, "a.txt")["reason"] == "no_changes"
    with pytest.raises(VersionError):
        st.hunk_view(cp, "otro.txt")
    with pytest.raises(VersionError):
        st.review_hunk(cp, "../fuera.txt", "0-x", "reject")


def test_cada_rechazo_guarda_un_punto_de_deshacer(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    ids = _ids(st, cp, "a.txt")
    r = st.review_hunk(cp, "a.txt", ids[0], "reject")
    antes_del_rechazo = DESPUES
    assert r["undo_cp"] is not None and _real(st, "a.txt") != antes_del_rechazo
    st.restore(r["undo_cp"])                                           # deshacer el rechazo
    assert _real(st, "a.txt") == antes_del_rechazo


def test_las_decisiones_persisten_al_reabrir_el_almacen(st, tmp_path):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    ids = _ids(st, cp, "a.txt")
    st.review_hunk(cp, "a.txt", ids[0], "reject")
    st.close()
    st2 = VersionStore(st.root, tmp_path / "store")
    try:
        v = st2.hunk_view(cp, "a.txt")
        assert [h["state"] for h in v["hunks"]] == ["rejected", "pending", "pending"] and v["expected"] == sha(_real(st2, "a.txt"))
        assert st2.review_hunk(cp, "a.txt", ids[1], "reject")["conflict"] is False
    finally:
        st2.close()


# ── interacción con la revisión por archivo, el deshacer del turno y volver a un punto ──
def test_rechazar_el_archivo_tras_rechazar_bloques_no_es_falso_conflicto(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    ids = _ids(st, cp, "a.txt")
    st.review_hunk(cp, "a.txt", ids[0], "reject")
    r = st.restore_files(cp, ["a.txt"])
    assert r["conflicts"] == [] and r["restored"] == ["a.txt"] and _real(st, "a.txt") == ANTES
    assert st.hunk_view(cp, "a.txt")["state"] == "pending"            # las decisiones por bloque se limpian


def test_deshacer_el_turno_tras_rechazar_bloques_no_es_falso_conflicto(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    st.review_hunk(cp, "a.txt", _ids(st, cp, "a.txt")[1], "reject")
    r = st.restore(cp)
    assert r["conflicts"] == [] and _real(st, "a.txt") == ANTES


def test_rechazar_el_archivo_con_edicion_a_mano_sigue_siendo_conflicto_y_force_guarda_la_tuya(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    st.review_hunk(cp, "a.txt", _ids(st, cp, "a.txt")[0], "reject")
    (st.root / "a.txt").write_bytes(b"mia\n")
    assert st.restore_files(cp, ["a.txt"])["conflicts"] == ["a.txt"] and _real(st, "a.txt") == b"mia\n"
    r = st.restore_files(cp, ["a.txt"], force=True)
    assert _real(st, "a.txt") == ANTES
    st.restore(r["undo_cp"])
    assert _real(st, "a.txt") == b"mia\n"


def test_aceptar_el_archivo_con_decisiones_por_bloque_acepta_lo_pendiente_y_respeta_lo_rechazado(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    ids = _ids(st, cp, "a.txt")
    st.review_hunk(cp, "a.txt", ids[0], "reject")
    assert st.accept_pending_hunks(cp, "a.txt") == "mixed"
    v = st.hunk_view(cp, "a.txt")
    assert [h["state"] for h in v["hunks"]] == ["rejected", "accepted", "accepted"]
    cp2 = _turno(st, "n.txt", ANTES, DESPUES)
    assert st.accept_pending_hunks(cp2, "n.txt") is None               # sin decisiones por bloque: vale el aceptar de siempre


def test_volver_a_un_punto_tras_rechazar_bloques_no_da_conflicto(st):
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    st.review_hunk(cp, "a.txt", _ids(st, cp, "a.txt")[0], "reject")
    plan = st.rewind_plan(cp)
    assert plan["conflicts"] == []
    r = st.rewind(cp)
    assert r["conflicts"] == [] and _real(st, "a.txt") == ANTES


def test_el_resto_de_archivos_del_turno_no_se_toca(st):
    (st.root / "b.txt").write_bytes(b"b\n")
    cp = _turno(st, "a.txt", ANTES, DESPUES)
    st.write(cp, "b.txt", b"b2\n")
    st.review_hunk(cp, "a.txt", _ids(st, cp, "a.txt")[0], "reject")
    assert _real(st, "b.txt") == b"b2\n"


# ── HTTP ────────────────────────────────────────────────────────────────────
def _app(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0"))
    (tmp_path / "ws0").mkdir(exist_ok=True)
    from app import create_app
    return create_app()


def test_http_revision_por_bloque_de_extremo_a_extremo(tmp_path, monkeypatch):
    proj = tmp_path / "proy"
    proj.mkdir()
    (proj / "a.txt").write_bytes(ANTES)
    (proj / "b.bin").write_bytes(b"\x00\x01")
    app = _app(tmp_path, monkeypatch)
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        fid = c.post("/api/code/folders", headers=h, json={"path": str(proj)}).json()
        fid = fid.get("id") or fid["folder"]["id"]
        from app.routes.code import _store
        st = _store(fid)
        cp = st.begin("c1", "job", "agente")
        st.write(cp, "a.txt", DESPUES)
        st.write(cp, "b.bin", b"\x00\x02")
        st.write(cp, "n.txt", b"nuevo\n")
        base = f"/api/code/folders/{fid}/changes/{cp}"
        d = c.get(base, headers=h).json()
        assert d["hunks"] is True
        fa = next(f for f in d["files"] if f["path"] == "a.txt")
        assert len(fa["hunks"]) == 3 and fa["review"] == "pending" and fa["conflict"] is False
        assert fa["hunks"][0].keys() >= {"id", "index", "header", "lines", "state", "removed", "added", "truncated", "no_newline_at_eof"}
        assert next(f for f in d["files"] if f["path"] == "b.bin")["hunks_reason"] == "binary"
        assert next(f for f in d["files"] if f["path"] == "n.txt")["hunks"] is None
        assert d["summary"] == {"files": 3, "accepted": 0, "rejected": 0, "pending": 3, "partial": 0, "mixed": 0}
        rv = base + "/review"
        r = c.post(rv, headers=h, json={"path": "a.txt", "action": "reject", "hunk": fa["hunks"][1]["id"]})
        assert r.status_code == 200 and r.json()["review"] == "partial" and r.json()["changed"] is True and r.json()["undo_cp"]
        assert (proj / "a.txt").read_bytes() == b"uno\nDOS\ntres\ncuatro\ncinco\nseis\nsiete\nocho\nNUEVE\ndiez\n"
        d = c.get(base, headers=h).json()
        fa = next(f for f in d["files"] if f["path"] == "a.txt")
        assert fa["review"] == "partial" and fa["conflict"] is False and [x["state"] for x in fa["hunks"]] == ["pending", "rejected", "pending"]
        assert d["summary"]["partial"] == 1 and d["summary"]["pending"] == 2
        # obsoleto, no soportado, entrada inválida
        r = c.post(rv, headers=h, json={"path": "a.txt", "action": "reject", "hunk": "7-aaaaaaaaaa"})
        assert r.status_code == 409 and r.json()["error_key"] == "err.code_hunk_stale"
        r = c.post(rv, headers=h, json={"path": "b.bin", "action": "reject", "hunk": "0-aaaaaaaaaa"})
        assert r.status_code == 400 and r.json()["error_key"] == "err.code_hunk_unsupported" and r.json()["reason"] == "binary"
        r = c.post(rv, headers=h, json={"path": "n.txt", "action": "accept", "hunk": "0-aaaaaaaaaa"})
        assert r.status_code == 400 and r.json()["error_key"] == "err.code_hunk_unsupported"
        assert c.post(rv, headers=h, json={"path": "a.txt", "action": "reject", "hunk": ""}).status_code == 400
        assert c.post(rv, headers=h, json={"path": "a.txt", "action": "reject", "hunk": 3}).status_code == 400
        assert c.post(rv, headers=h, json={"path": "a.txt", "action": "bypass", "hunk": fa["hunks"][0]["id"]}).status_code == 400
        assert c.post(rv, headers=h, json={"path": "../x", "action": "reject", "hunk": fa["hunks"][0]["id"]}).status_code == 400
        # edición a mano → 409 con la misma clave que la revisión por archivo y sin tocar nada
        (proj / "a.txt").write_bytes(b"a mano\n")
        r = c.post(rv, headers=h, json={"path": "a.txt", "action": "reject", "hunk": fa["hunks"][0]["id"], "force": True})
        assert r.status_code == 409 and r.json()["error_key"] == "err.code_edited_after" and r.json()["conflicts"] == ["a.txt"]
        assert (proj / "a.txt").read_bytes() == b"a mano\n"


def test_http_aceptar_archivo_con_bloques_decididos_y_rechazar_archivo_tras_bloques(tmp_path, monkeypatch):
    proj = tmp_path / "proy"
    proj.mkdir()
    (proj / "a.txt").write_bytes(ANTES)
    app = _app(tmp_path, monkeypatch)
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        fid = c.post("/api/code/folders", headers=h, json={"path": str(proj)}).json()
        fid = fid.get("id") or fid["folder"]["id"]
        from app.routes.code import _store
        st = _store(fid)
        cp = st.begin("c1", "job", "agente")
        st.write(cp, "a.txt", DESPUES)
        rv = f"/api/code/folders/{fid}/changes/{cp}/review"
        ids = [x["id"] for x in c.get(f"/api/code/folders/{fid}/changes/{cp}", headers=h).json()["files"][0]["hunks"]]
        c.post(rv, headers=h, json={"path": "a.txt", "action": "reject", "hunk": ids[0]})
        r = c.post(rv, headers=h, json={"path": "a.txt", "action": "accept"})
        assert r.status_code == 200 and r.json()["review"] == "mixed"
        d = c.get(f"/api/code/folders/{fid}/changes/{cp}", headers=h).json()
        assert d["summary"]["mixed"] == 1 and d["files"][0]["review"] == "mixed"
        r = c.post(rv, headers=h, json={"path": "a.txt", "action": "reject"})
        assert r.status_code == 200 and (proj / "a.txt").read_bytes() == ANTES and r.json()["review"] == "rejected"
