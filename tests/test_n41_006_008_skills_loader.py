"""N41-006 (/plugin:skill y nombre corto ambiguo), N41-007 (el modo filtra antes de elegir; tokens exactos),
N41-008 (reload publica el catálogo de golpe; lo inválido no pisa lo activo)."""
import threading
import time
from pathlib import Path

import pytest

from app.skills import loader
from app.skills.loader import SkillRegistry, parse_modes, skill_modes


def _skill(base: Path, nombre: str, desc="Prepara reuniones de ventas. Úsala cuando pidan preparar una llamada de ventas.",
           triggers="", modes=None, body="1. Prepara.\n"):
    d = base / nombre
    d.mkdir(parents=True, exist_ok=True)
    meta = []
    if triggers:
        meta.append(f"  andromeda-triggers: {triggers}")
    if modes:
        meta.append(f"  andromeda-modes: {modes}")
    fm = f"---\nname: {nombre}\ndescription: {desc}\n" + ("metadata:\n" + "\n".join(meta) + "\n" if meta else "") + "---\n" + body
    (d / "SKILL.md").write_text(fm, encoding="utf-8")


def _reg(tmp_path, plugins: dict[str, list[str]], fabrica: list[str] = ()):
    fab = tmp_path / "fab"
    fab.mkdir(exist_ok=True)
    for n in fabrica:
        _skill(fab, n)
    extra = []
    for plug, nombres in plugins.items():
        d = tmp_path / "plug" / plug / "skills"
        for n in nombres:
            _skill(d, n, desc=f"Skill {n} del plugin {plug}. Úsala cuando haga falta {plug}.")
        extra.append((d, plug, ("chat", "code")))
    reg = SkillRegistry(fab, tmp_path / "u")
    reg.set_extra_dirs(extra)
    return reg


# N41-006 ──────────────────────────────────────────────────────────────────────────────────────────
def test_slash_cualificado_resuelve_cada_plugin(tmp_path):
    reg = _reg(tmp_path, {"alpha": ["call-prep", "solo"], "beta": ["call-prep"]})
    a, resto = reg.resolve("/alpha:call-prep dame el plan")
    b, _ = reg.resolve("/beta:call-prep")
    assert a.plugin == "alpha" and b.plugin == "beta" and a is not b and resto == "dame el plan"
    assert reg.resolve("/alpha:solo")[0].id == "solo" and reg.resolve("/solo")[0].plugin == "alpha"


def test_nombre_corto_ambiguo_no_elige_en_silencio(tmp_path):
    reg = _reg(tmp_path, {"alpha": ["call-prep"], "beta": ["call-prep"]})
    d = reg.resolve_detail("/call-prep hola")
    assert d["skill"] is None and d["ambiguous"] == ["alpha:call-prep", "beta:call-prep"]
    assert reg.resolve("/call-prep hola") == (None, "/call-prep hola")


def test_la_de_fabrica_manda_sobre_las_de_plugin_y_lo_desconocido_o_peligroso_no_resuelve(tmp_path):
    reg = _reg(tmp_path, {"alpha": ["resumen"], "beta": ["resumen"]}, fabrica=["resumen"])
    assert reg.resolve("/resumen")[0].plugin == "" and reg.resolve("/alpha:resumen")[0].plugin == "alpha"
    for malo in ("/fantasma", "/alpha:fantasma", "/ghost:resumen", "/alpha:../x", "/etc/passwd", "/alpha:resumen:otro", "/:resumen"):
        assert reg.resolve(malo)[0] is None, malo
    assert reg.resolve_detail("/alpha:../x")["ambiguous"] == []


# N41-007 ──────────────────────────────────────────────────────────────────────────────────────────
def test_rival_de_otro_modo_no_oculta_a_la_valida(tmp_path):
    fab = tmp_path / "fab"
    desc = "Redacta correos formales de ventas para clientes. Úsala cuando pidan redactar un correo formal de ventas."
    _skill(fab, "correo-chat", desc=desc, triggers="redactar correo formal ventas", modes="chat")
    _skill(fab, "correo-code", desc=desc, triggers="redactar correo formal ventas", modes="code")
    reg = SkillRegistry(fab, None)
    prompt = "necesito redactar un correo formal de ventas para un cliente"
    assert [s.id for s in reg.match(prompt, mode="chat")] == ["correo-chat"]
    assert [s.id for s in reg.match(prompt, mode="code")] == ["correo-code"]
    assert reg.match(prompt) == []                                  # sin modo, el empate sigue siendo ambiguo: no se elige


def test_muchas_de_otro_modo_no_llenan_el_top(tmp_path):
    fab = tmp_path / "fab"
    for i in range(12):
        _skill(fab, f"ruido-{i}", desc="Analiza facturas trimestrales del cliente. Úsala cuando pidan analizar facturas trimestrales.",
               triggers="analizar facturas trimestrales cliente " * 3, modes="code")
    _skill(fab, "facturas-chat", desc="Analiza facturas trimestrales del cliente. Úsala cuando pidan analizar facturas.",
           triggers="analizar facturas", modes="chat")
    reg = SkillRegistry(fab, None)
    assert [s.id for s in reg.match("analizar las facturas trimestrales del cliente", mode="chat")] == ["facturas-chat"]


@pytest.mark.parametrize("raw,esperado", [(None, ("chat", "code")), ("", ("chat", "code")), ("chat", ("chat",)), ("code", ("code",)),
                                          ("chat, code", ("chat", "code")), ("[code]", ("code",)), ("chat code", ("chat", "code")),
                                          ("invalid-code", ()), ("codecs", ()), ("chatty", ()), ("chat, codee", ("chat",))])
def test_modos_por_tokens_exactos(raw, esperado):
    class S:
        plugin_modes = ()
        metadata = {"andromeda-modes": raw}
    assert skill_modes(S) == esperado


def test_modo_desconocido_es_visible_en_la_carga(tmp_path):
    fab = tmp_path / "fab"
    _skill(fab, "rara", modes="chat, codee")
    reg = SkillRegistry(fab, None)
    assert any("andromeda-modes" in w and "codee" in w for w in reg.skills["rara"].warnings)
    assert parse_modes("chat, codee") == (("chat",), ["codee"])


# N41-008 ──────────────────────────────────────────────────────────────────────────────────────────
def _catalogo(tmp_path, n=12):
    fab = tmp_path / "fab"
    for i in range(n):
        _skill(fab, f"skill-{i:02d}")
    return SkillRegistry(fab, tmp_path / "u"), n


def test_durante_el_reload_los_lectores_ven_siempre_el_catalogo_completo(tmp_path, monkeypatch):
    reg, n = _catalogo(tmp_path)
    vistos = []
    real = loader._load_skill

    def espia(md, **k):
        vistos.append((len(reg.skills), len(reg.list_skills()), reg._index is not None and len(reg._index.chunks) > 0))
        return real(md, **k)
    monkeypatch.setattr(loader, "_load_skill", espia)
    assert reg.reload() == n
    assert len(vistos) == n and all(v == (n, n, True) for v in vistos)


def test_lectores_en_hilos_nunca_ven_medio_catalogo(tmp_path):
    reg, n = _catalogo(tmp_path, 20)
    parar, malos = threading.Event(), []

    def lector():
        while not parar.is_set():
            c = len(reg.skills)
            if c != n:
                malos.append(c)
            time.sleep(0.0005)                                      # sin bucle ocupado: no ahoga al hilo que recarga
    hilos = [threading.Thread(target=lector) for _ in range(3)]
    [h.start() for h in hilos]
    try:
        for _ in range(15):
            reg.reload()
    finally:
        parar.set()
        [h.join(5) for h in hilos]
    assert malos == []


def test_si_el_reload_falla_el_catalogo_activo_no_cambia(tmp_path, monkeypatch):
    reg, n = _catalogo(tmp_path)
    antes = reg.skills
    monkeypatch.setattr(loader.BM25Index, "add_document", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("índice roto")))
    with pytest.raises(RuntimeError):
        reg.reload()
    assert reg.skills is antes and len(reg.skills) == n and reg._index is not None


def test_restaurar_version_invalida_no_toca_la_skill_ni_el_historial(tmp_path):
    reg = SkillRegistry(tmp_path / "fab", tmp_path / "datos" / "skills")
    reg.save_user_skill("mi-skill", "M", "Hace algo. Úsala cuando haga falta.", "uno")
    reg.save_user_skill("mi-skill", "M", "Hace algo. Úsala cuando haga falta.", "dos")
    h = reg._history_dir("mi-skill")
    malo = h / "20250101T000000-000000.md"
    malo.write_text("sin frontmatter válido", encoding="utf-8")
    activo = (reg.user_skills_dir / "mi-skill" / "SKILL.md").read_text(encoding="utf-8")
    versiones = sorted(p.name for p in h.glob("*.md"))
    with pytest.raises(ValueError, match="ya no es válida"):
        reg.restore_version("mi-skill", "20250101T000000-000000")
    assert (reg.user_skills_dir / "mi-skill" / "SKILL.md").read_text(encoding="utf-8") == activo
    assert sorted(p.name for p in h.glob("*.md")) == versiones
    assert reg.skills["mi-skill"].body.strip() == "dos"
