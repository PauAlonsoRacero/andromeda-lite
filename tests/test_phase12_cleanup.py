"""Fase 12 (maestro 1.2) · limpieza: BM25 único, huérfanos fuera, versión única, rutas con token, hiddenimports honestos."""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "backend/app"


def test_bm25_unificado_da_los_mismos_resultados_que_las_tres_copias_antiguas():
    # Valores calculados con la implementación ANTERIOR (tres copias); no deben cambiar.
    from app.mcp import tool_budget as tb
    from app.memory.ranking import BM25, content_terms
    from app.rag.bm25 import BM25Index
    idx = BM25Index("/tmp/_no_se_guarda.json", persist=False)
    idx.add_document("a", "La canción del pirata es una poesía famosa.\n\nEl barco veloz navega por el mar.")
    idx.add_document("b", "Configurar el servidor de bases de datos PostgreSQL en producción con réplicas.")
    idx.add_document("c", "Receta de paella valenciana con arroz, pollo y garrofón.")
    assert [(r["id"], r["score"]) for r in idx.query("canción pirata mar", 5)] == [("a#0", 2.607)]
    assert [(r["id"], r["score"]) for r in idx.query("servidor postgres réplicas", 5)] == [("b#0", 1.937)]
    b = BM25(["Le gusta el café sin azúcar", "Vive en Badalona cerca de Barcelona",
              "Estudia ASIR y quiere ser ingeniero MLOps", "Tiene un perro llamado Max"])
    assert [round(x, 6) for x in b.score(content_terms("dónde vive en Barcelona"))] == [0.0, 2.337811, 0.0, 0.0]
    tools = [{"name": "read_file", "description": "Read a file from disk"}, {"name": "createIssue", "description": "Create a GitHub issue"},
             {"name": "send_mail", "description": "Envía un correo electrónico"}]
    ix = tb.ToolIndex(tools)
    assert [(r["name"], r["score"]) for r in ix.search("crear issue github")] == [("createIssue", 2.251)]
    assert [(r["name"], r["score"]) for r in ix.search("correo")] == [("send_mail", 0.922)]
    assert [(r["name"], r["score"]) for r in ix.search("read file")] == [("read_file", 3.157)]


def test_solo_core_bm25_define_la_formula_okapi():
    for rel in ("rag/bm25.py", "memory/ranking.py", "mcp/tool_budget.py"):
        src = (APP / rel).read_text(encoding="utf-8")
        assert "app.core.bm25" in src, rel
        assert "math.log(1 + (" not in src, f"{rel} aún copia el IDF"
        assert "unicodedata" not in src, f"{rel} aún copia la normalización con acentos"
    from app.core.bm25 import fold, idf, term_score
    assert fold("Canción ÁÉÍ") == "cancion aei"
    assert idf(10, 0) > idf(10, 9) > 0 and term_score(1.0, 0, 5, 5) == 0.0


def test_huerfanos_de_pro_fuera_del_arbol_de_lite():
    for rel in ("core/model_health.py", "specialists/personality_profiles.py"):
        assert not (APP / rel).exists(), rel
    assert "model_health" not in (ROOT / "build_desktop.spec").read_text(encoding="utf-8")
    # nada del código vivo los importa
    for f in list(APP.rglob("*.py")) + list((ROOT / "tests").glob("*.py")):
        if f.name == "test_phase12_cleanup.py":
            continue
        t = f.read_text(encoding="utf-8")
        assert "model_health" not in t and "personality_profiles" not in t, f


def test_version_unica_en_todas_partes():
    ver = (ROOT / "VERSION").read_text().strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", ver)
    from app.config import Settings
    assert Settings().app_version == ver
    assert f"'{ver}'" in (ROOT / "frontend/src/version.js").read_text(encoding="utf-8")
    assert f'"version": "{ver}"' in (ROOT / "frontend/package.json").read_text(encoding="utf-8")
    build = re.search(r"APP_BUILD = '(\d{8})'", (ROOT / "frontend/src/version.js").read_text(encoding="utf-8")).group(1)
    assert build >= "20261030", "APP_BUILD caducado"


def test_ninguna_ruta_de_la_api_muta_sin_token_ni_responde_con_host_ajeno():
    """Recorre TODAS las rutas /api del esquema OpenAPI (app.routes ya no las enumera: FastAPI envuelve los routers).

    Diseño real (middleware_security.py): los métodos que MODIFICAN (POST/PUT/PATCH/DELETE) exigen token de sesión; las lecturas (GET)
    no llevan token pero SÍ validan el Host (defensa contra DNS rebinding). Por eso el test comprueba esas dos garantías en cada ruta
    nueva: sin token → 403 al mutar; con Host ajeno → 403 en cualquier método (el manejador ni se ejecuta)."""
    from fastapi.testclient import TestClient

    from app import create_app
    app = create_app()
    sin_token = host_ajeno = 0
    fallos = []
    with TestClient(app) as c:
        for path, ops in app.openapi()["paths"].items():
            if not path.startswith("/api"):
                continue
            url = re.sub(r"\{[^}]+\}", "x", path)
            for m in ops:
                M = m.upper()
                if M not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                    continue
                r = c.request(M, url, headers={"Host": "evil.example.com"})
                host_ajeno += r.status_code == 403
                if r.status_code not in (403, 429):              # 429 = el limitador corta antes de llegar al manejador
                    fallos.append(("host", M, path, r.status_code))
                if M != "GET":
                    r = c.request(M, url, headers={"X-Andromeda-Token": ""})   # conftest inyecta el token por defecto: se anula
                    sin_token += r.status_code == 403
                    if r.status_code not in (403, 429, 503):          # 503 = modo solo lectura tras una migración fallida
                        fallos.append(("token", M, path, r.status_code))
    assert host_ajeno > 100 and sin_token > 60, (host_ajeno, sin_token)       # el test mide de verdad
    assert not fallos, fallos[:15]


def test_hiddenimports_del_spec_apuntan_a_modulos_que_existen():
    spec = (ROOT / "build_desktop.spec").read_text(encoding="utf-8")
    mods = set(re.findall(r'"(app\.[a-z0-9_.]+)"', spec))
    assert mods
    for m in mods:
        p = APP.joinpath(*m.split(".")[1:])
        assert p.with_suffix(".py").exists() or (p / "__init__.py").exists(), f"hiddenimport muerto: {m}"
