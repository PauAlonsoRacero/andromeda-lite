"""N4-008 (zip: duplicados/colisiones, mismo inventario y hashes), N4-009 (staging único, sin sobrescribir ni borrar lo ajeno),
N4-010 (el escáner no lee archivos grandes enteros; escaneo incompleto visible, no sello seguro por high=0)."""
import hashlib
import io
import os
import threading
import zipfile

import pytest

from app.skills import scanner, spec

FM = "---\nname: mi-skill\ndescription: Hace algo. Úsala cuando haga falta.\n---\nHaz esto.\n"


def _zip(entradas) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, c in entradas:
            z.writestr(n, c)
    return buf.getvalue()


BASE = [("mi-skill/SKILL.md", FM), ("mi-skill/references/a.md", "texto")]


# N4-008 ───────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("extra", [
    ("mi-skill/SKILL.md", "---\nname: mi-skill\ndescription: Otra. Úsala siempre.\n---\nMALO\n"),   # SKILL duplicado exacto
    ("mi-skill/REFERENCES/A.md", "otro"),                                                          # solo mayúsculas
    ("mi-skill\\references\\a.md", "otro"),                                                        # separador distinto
    ("mi-skill/references/./a.md", "otro"),                                                        # no canónica
    ("mi-skill//references/b.md", "otro"),
    ("mi-skill/references/a.md/x.md", "otro"),                                                     # archivo y carpeta
])
def test_zip_con_duplicados_o_colisiones_se_rechaza_entero(extra):
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")                                   # zipfile avisa de nombres duplicados
        data = _zip([*BASE, extra])
    info = spec.inspect_zip(data)
    assert not info["ok"] and not info["format_valid"] and info["errors"]


def test_unicode_equivalente_colisiona():
    data = _zip([*BASE, ("mi-skill/references/café.md", "a"), ("mi-skill/references/café.md", "b")])
    assert not spec.inspect_zip(data)["ok"]


def test_inspeccion_y_extraccion_coinciden_en_inventario_y_hashes(tmp_path):
    data = _zip([*BASE, ("mi-skill/scripts/x.sh", "echo hola\n")])
    info = spec.inspect_zip(data)
    assert info["ok"] and set(info["hashes"]) == set(info["files"])
    dest = spec.extract_zip(data, tmp_path / "u")
    en_disco = {p.relative_to(dest).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in dest.rglob("*") if p.is_file()}
    assert en_disco == info["hashes"]


def test_extraccion_falla_si_lo_escrito_no_es_la_vista_previa(tmp_path, monkeypatch):
    data = _zip(BASE)
    real = spec.inspect_zip

    def mentiroso(d):
        r = real(d)
        r["hashes"] = {**r["hashes"], "references/a.md": "0" * 64}
        return r
    monkeypatch.setattr(spec, "inspect_zip", mentiroso)
    with pytest.raises(ValueError, match="vista previa"):
        spec.extract_zip(data, tmp_path / "u")
    assert not (tmp_path / "u" / "mi-skill").exists() and not list((tmp_path / "u").glob(".incoming-*"))


# N4-009 ───────────────────────────────────────────────────────────────────────────────────────────
def test_dos_extracciones_del_mismo_nombre_una_integra_y_la_otra_409(tmp_path):
    data = _zip(BASE)
    destino = tmp_path / "u"
    resultados, barrera = [], threading.Barrier(2)

    def job():
        barrera.wait()
        try:
            resultados.append(("ok", spec.extract_zip(data, destino)))
        except ValueError as exc:
            resultados.append(("err", str(exc)))
    hilos = [threading.Thread(target=job) for _ in range(2)]
    [h.start() for h in hilos]
    [h.join(10) for h in hilos]
    assert sorted(r[0] for r in resultados) == ["err", "ok"] and "ya existe" in next(r[1] for r in resultados if r[0] == "err")
    assert (destino / "mi-skill" / "SKILL.md").read_text(encoding="utf-8") == FM
    assert not list(destino.glob(".incoming-*"))


def test_el_staging_ajeno_no_se_borra_y_no_se_reutiliza(tmp_path):
    destino = tmp_path / "u"
    ajeno = destino / ".incoming-mi-skill"                                    # el nombre fijo de antes
    ajeno.mkdir(parents=True)
    (ajeno / "otro-job.txt").write_text("en curso", encoding="utf-8")
    spec.extract_zip(_zip(BASE), destino)
    assert (ajeno / "otro-job.txt").read_text(encoding="utf-8") == "en curso"


def test_no_pisa_una_skill_existente_con_contenido(tmp_path, monkeypatch):
    destino = tmp_path / "u"
    existente = destino / "mi-skill"
    existente.mkdir(parents=True)
    (existente / "SKILL.md").write_text("mio", encoding="utf-8")
    with pytest.raises(ValueError, match="ya existe"):
        spec.extract_zip(_zip(BASE), destino)
    # carrera: aparece entre la comprobación y la publicación
    existente2 = destino / "mi-skill"
    real_exists = type(existente2).exists
    monkeypatch.setattr(type(existente2), "exists", lambda self: False if self.name == "mi-skill" else real_exists(self))
    with pytest.raises(ValueError, match="ya existe"):
        spec.extract_zip(_zip(BASE), destino)
    assert (existente / "SKILL.md").read_text(encoding="utf-8") == "mio" and not list(destino.glob(".incoming-*"))


def test_fallo_a_mitad_limpia_solo_su_staging(tmp_path, monkeypatch):
    destino = tmp_path / "u"
    destino.mkdir()
    otro = destino / ".incoming-ajeno"
    otro.mkdir()
    monkeypatch.setattr(os, "rename", lambda *a, **k: (_ for _ in ()).throw(PermissionError("sin permiso")))
    with pytest.raises(PermissionError):
        spec.extract_zip(_zip(BASE), destino)
    assert otro.exists() and [p.name for p in destino.glob(".incoming-*")] == [".incoming-ajeno"]


# N4-010 ───────────────────────────────────────────────────────────────────────────────────────────
def _carpeta(tmp_path, extra=None):
    d = tmp_path / "mi-skill"
    d.mkdir()
    (d / "SKILL.md").write_text(FM, encoding="utf-8")
    for rel, c in (extra or {}).items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_bytes(c if isinstance(c, bytes) else c.encode())
    return d


def test_archivo_grande_en_carpeta_no_se_lee_entero_y_queda_incompleto(tmp_path, monkeypatch):
    d = _carpeta(tmp_path, {"references/gigante.md": b"a" * (scanner.MAX_SCAN_BYTES * 4)})
    visto = []
    real = scanner.scan_file
    monkeypatch.setattr(scanner, "scan_file", lambda rel, data, **k: visto.append(len(data)) or real(rel, data, **k))
    r = spec.validate_folder(d)
    assert r["ok"] and r["format_valid"] and r["scan"]["high"] == 0
    assert max(visto, default=0) <= scanner.MAX_SCAN_BYTES + 1          # jamás se entrega el archivo entero
    assert r["scan"]["scan_status"] == "incomplete" and "references/gigante.md" in r["scan"]["unreviewed"]


def test_zip_con_archivo_grande_no_lo_lee_para_escanear_y_queda_incompleto(monkeypatch):
    grande = os.urandom(scanner.MAX_SCAN_BYTES * 3)          # incompresible: no dispara el filtro de ratio
    visto = []
    real = scanner.scan_file
    monkeypatch.setattr(scanner, "scan_file", lambda rel, data, **k: visto.append(len(data)) or real(rel, data, **k))
    info = spec.inspect_zip(_zip([*BASE, ("mi-skill/references/gigante.md", grande)]))
    assert info["ok"] and info["format_valid"] and info["scan"]["high"] == 0
    assert max(visto, default=0) <= scanner.MAX_SCAN_BYTES
    assert info["scan"]["scan_status"] == "incomplete" and "references/gigante.md" in info["scan"]["unreviewed"]


def test_binario_y_tipos_no_revisados_son_visibles_aunque_high_sea_cero(tmp_path):
    d = _carpeta(tmp_path, {"references/b.md": b"\x00\x01\x02", "assets/logo.png": b"\x89PNG"})
    s = spec.validate_folder(d)["scan"]
    assert s["high"] == 0 and s["scan_status"] == "incomplete"
    assert {"references/b.md", "assets/logo.png"} <= set(s["unreviewed"])


def test_inventario_completo_y_revisado_es_complete(tmp_path):
    s = spec.validate_folder(_carpeta(tmp_path, {"references/a.md": "texto normal"}))["scan"]
    assert s["scan_status"] == "complete" and s["unreviewed"] == []


def test_recorrido_acotado_en_carpeta_con_demasiados_archivos(tmp_path, monkeypatch):
    monkeypatch.setattr(spec, "ZIP_MAX_FILES", 5)
    d = _carpeta(tmp_path, {f"references/f{i}.md": "x" for i in range(30)})
    r = spec.validate_folder(d)
    assert len(r["files"]) == 5 and r["scan"]["scan_status"] == "incomplete"
    assert any("más de 5" in w for w in r["warnings"])


def test_cuota_total_de_lectura(tmp_path, monkeypatch):
    monkeypatch.setattr(scanner, "MAX_SCAN_TOTAL", 10)
    d = _carpeta(tmp_path, {"references/a.md": "a" * 8, "references/b.md": "b" * 8})
    s = spec.validate_folder(d)["scan"]
    assert s["scan_status"] == "incomplete" and any(f["rule"] == "scan-quota" for f in s["findings"])


def test_skill_md_gigante_no_se_lee_entero(tmp_path):
    d = tmp_path / "mi-skill"
    d.mkdir()
    (d / "SKILL.md").write_bytes(b"---\nname: mi-skill\n---\n" + b"x" * (spec.ZIP_MAX_FILE + 10))
    r = spec.parse_skill_file(d / "SKILL.md")
    assert not r.ok and "demasiado grande" in r.errors[0].message
