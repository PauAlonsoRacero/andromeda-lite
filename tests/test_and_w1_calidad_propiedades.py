"""AND-53: pruebas de PROPIEDADES de permisos y persistencia (rutas, argumentos reordenados, caducidad, aprobación de un solo uso).

`hypothesis` no está en el repo (ni en requirements-dev.txt): generador propio con semilla REGISTRADA. Cambia la semilla con
ANDROMEDA_PROP_SEED=<n>; el valor usado sale en cada fallo y en el informe de pytest (`record_property`).
Todo el sistema de archivos que se toca vive en `tmp_path`; los symlinks se omiten si el SO no los permite.
Cada propiedad es una función que DEVUELVE los fallos: así se prueba también que detecta un validador mutado (mutación controlada).
"""
import inspect
import os
import random
import unicodedata
from pathlib import Path

import pytest

from app.agent.permissions import PermissionEngine
from app.core import permissions as perm
from app.core import workspace as ws

SEED = int(os.environ.get("ANDROMEDA_PROP_SEED", "20261202"))
CASOS = 120


@pytest.fixture(autouse=True)
def _semilla(record_property):
    record_property("andromeda_prop_seed", SEED)
    yield


def _rng(tag: str) -> random.Random:
    return random.Random(f"{SEED}:{tag}")


# ── rutas ──────────────────────────────────────────────────────────────────
_SEGMENTOS = ["a", "docs", "src", "ñandú", "日本語", "café", "café", "emoji😀", "con espacio", ".oculto", "x.y", "..", ".", "", "UPPER", "a" * 40]


def _ruta_generada(rng: random.Random) -> str:
    segs = [rng.choice(_SEGMENTOS) for _ in range(rng.randint(1, 6))]
    ruta = rng.choice(["/", "\\"]).join(segs)
    if rng.random() < 0.2:
        ruta = unicodedata.normalize(rng.choice(["NFC", "NFD"]), ruta)
    return ruta


def _dentro(raiz: Path, p: Path) -> bool:
    return p == raiz or raiz in p.parents


def prop_confinamiento(resolver, raiz: Path, fuera: Path, rng: random.Random, n: int = CASOS) -> list[str]:
    """Una ruta o se rechaza (WorkspaceError) o queda DENTRO de la raíz; las que pasan por un symlink hacia fuera o son absolutas ajenas se rechazan."""
    fallos: list[str] = []
    raiz = raiz.resolve()
    for _ in range(n):
        r = _ruta_generada(rng)
        try:
            res = resolver(raiz, r).resolve()
        except ws.WorkspaceError:
            continue
        except Exception as exc:                                    # noqa: BLE001
            fallos.append(f"excepción no controlada ({type(exc).__name__}) con {r!r}")
            continue
        if not _dentro(raiz, res):
            fallos.append(f"ruta generada escapa: {r!r} -> {res}")
    for tramo in ("salida", "salida/sub", "salida/../salida"):
        for cola in ("", "/secreto.txt", "/nuevo/x"):
            try:
                res = resolver(raiz, tramo + cola).resolve()
            except ws.WorkspaceError:
                continue
            except Exception as exc:                                # noqa: BLE001 — un fallo NO controlado del validador también es un fallo
                fallos.append(f"excepción no controlada ({type(exc).__name__}) con {tramo + cola!r}")
                continue
            fallos.append(f"symlink hacia fuera aceptado: {tramo + cola!r} -> {res}")
    for _ in range(20):
        absoluta = (fuera / rng.choice(_SEGMENTOS[:9])).as_posix()
        try:
            resolver(raiz, absoluta)
            fallos.append(f"ruta absoluta ajena aceptada: {absoluta!r}")
        except ws.WorkspaceError:
            pass
    return fallos


def _escenario_symlink(tmp_path: Path) -> tuple[Path, Path]:
    raiz, fuera = tmp_path / "raiz", tmp_path / "fuera"
    raiz.mkdir()
    fuera.mkdir()
    (fuera / "secreto.txt").write_text("no", encoding="utf-8")
    try:
        os.symlink(fuera, raiz / "salida", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("el SO no permite symlinks en tmp")
    return raiz, fuera


def _mutante_sin_contencion():
    """Copia de `_resolve_inside` con la comprobación de contención desactivada (la que cubre symlinks)."""
    src = inspect.getsource(ws._resolve_inside)
    marca = "if candidate != root and root not in candidate.parents:"
    assert marca in src, "el validador cambió: actualiza la mutación de esta prueba"
    ns = dict(vars(ws))
    exec(compile(src.replace(marca, "if False:"), "<mutante>", "exec"), ns)          # noqa: S102 — mutación controlada de una función propia
    return ns["_resolve_inside"]


def test_ruta_siempre_confinada_unicode_symlink_y_absolutas(tmp_path):
    raiz, fuera = _escenario_symlink(tmp_path)
    fallos = prop_confinamiento(ws._resolve_inside, raiz, fuera, _rng("rutas"))
    assert not fallos, f"semilla={SEED}: " + "; ".join(fallos[:5])


def test_la_propiedad_de_rutas_FALLA_con_el_validador_mutado(tmp_path):
    raiz, fuera = _escenario_symlink(tmp_path)
    fallos = prop_confinamiento(_mutante_sin_contencion(), raiz, fuera, _rng("rutas"))
    assert any("symlink" in f or "escapa" in f or "no controlada" in f for f in fallos), "la propiedad no detecta que se quitó la contención"


def test_ruta_unicode_dentro_de_la_raiz_se_acepta(tmp_path):
    raiz = (tmp_path / "r").resolve()
    raiz.mkdir()
    for nombre in ("日本語/ñandú.txt", "café/x", "emoji😀/y.md"):
        assert _dentro(raiz, ws._resolve_inside(raiz, nombre).resolve())


# ── argumentos reordenados ─────────────────────────────────────────────────
def _valor(rng: random.Random, prof: int = 0):
    t = rng.randint(0, 4 if prof < 2 else 2)
    if t == 0:
        return rng.randint(-5, 5)
    if t == 1:
        return rng.choice(["x", "ñ", "日本", "a b", ""])
    if t == 2:
        return rng.choice([True, False, None])
    if t == 3:
        return [_valor(rng, prof + 1) for _ in range(rng.randint(0, 3))]
    return {f"k{rng.randint(0, 9)}": _valor(rng, prof + 1) for _ in range(rng.randint(1, 4))}


def _reordena(v, rng: random.Random):
    if isinstance(v, dict):
        ks = list(v)
        rng.shuffle(ks)
        return {k: _reordena(v[k], rng) for k in ks}
    if isinstance(v, list):
        return [_reordena(x, rng) for x in v]                       # el orden de una LISTA es significativo: no se toca
    return v


def prop_huella_estable(huella, rng: random.Random, n: int = CASOS) -> list[str]:
    """Reordenar claves NO cambia la huella; cambiar un valor SÍ; el nombre de la herramienta cuenta."""
    fallos = []
    for i in range(n):
        args = {f"p{j}": _valor(rng) for j in range(rng.randint(2, 5))}
        if huella("t", args) != huella("t", _reordena(args, rng)):
            fallos.append(f"caso {i}: reordenar claves cambia la huella: {args!r}")
        if huella("t", args) == huella("otra", args):
            fallos.append(f"caso {i}: el nombre de la herramienta no entra en la huella")
        cambiado = dict(args, p0=("distinto", args["p0"]))
        if huella("t", args) == huella("t", cambiado):
            fallos.append(f"caso {i}: cambiar un argumento no cambia la huella")
    return fallos


def test_huella_de_aprobacion_estable_ante_reordenado_y_sensible_al_contenido():
    fallos = prop_huella_estable(PermissionEngine.fingerprint, _rng("huella"))
    assert not fallos, f"semilla={SEED}: " + "; ".join(fallos[:3])


def test_digest_de_llamada_estable_ante_reordenado():
    rng = _rng("digest")
    for _ in range(CASOS):
        args = {f"p{j}": _valor(rng) for j in range(rng.randint(2, 5))}
        ctx = {"project": "p", "ws": "w"}
        a = perm.ToolCall("model", "write_file", args, context=ctx).digest()
        b = perm.ToolCall("model", "write_file", _reordena(args, rng), context=dict(reversed(list(ctx.items())))).digest()
        assert a == b, f"semilla={SEED}"
        assert a != perm.ToolCall("model", "write_file", args, context={"project": "otro", "ws": "w"}).digest()


def test_la_propiedad_de_huella_FALLA_con_una_huella_mutada_sin_sort_keys():
    import hashlib
    import json

    def mutada(name, args):
        return hashlib.sha256(json.dumps([name, args], ensure_ascii=False, default=str).encode()).hexdigest()[:16]   # sin sort_keys
    assert prop_huella_estable(mutada, _rng("huella")), "la propiedad no detecta que se perdió la ordenación de claves"


# ── caducidad con reloj falso y aprobación de un solo uso ───────────────────
class Reloj:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def prop_aprobaciones(fabrica, rng: random.Random, n: int = CASOS) -> list[str]:
    fallos = []
    for i in range(n):
        ttl = float(rng.randint(1, 300))
        reloj = Reloj()
        s = fabrica(ttl, reloj)
        d1, d2 = f"d{i}a", f"d{i}b"
        s.request(d1, {"n": 1})
        s.request(d2, {"n": 2})
        if s.approve(d1) is None:
            fallos.append(f"caso {i}: no se pudo aprobar una petición vigente")
        dt = rng.choice([0, ttl, ttl - 0.5, ttl + 0.5, rng.uniform(0, 2 * ttl)])
        reloj.t += dt
        vigente = dt <= ttl
        if s.consume(d2):
            fallos.append(f"caso {i}: se consumió una aprobación que NUNCA se concedió (otro digest)")
        if s.consume(d1) != vigente:
            fallos.append(f"caso {i}: ttl={ttl} dt={dt}: esperado vigente={vigente}")
        if s.consume(d1):
            fallos.append(f"caso {i}: la aprobación se pudo usar dos veces")
        if s.approve(d1) is not None:
            fallos.append(f"caso {i}: una petición ya aprobada se pudo aprobar otra vez sin pedirla de nuevo")
        if (s.pending(d2) is not None) != vigente:
            fallos.append(f"caso {i}: la petición pendiente no caduca con el reloj (vigente={vigente})")
    return fallos


def _almacen_real(ttl, reloj):
    return perm.ApprovalStore(ttl=ttl, clock=reloj)


def test_aprobacion_de_un_solo_uso_y_caducidad_con_reloj_falso():
    fallos = prop_aprobaciones(_almacen_real, _rng("aprobaciones"))
    assert not fallos, f"semilla={SEED}: " + "; ".join(fallos[:3])


def test_la_propiedad_de_aprobaciones_FALLA_si_consume_no_gasta_la_aprobacion():
    class Mutante(perm.ApprovalStore):
        def consume(self, digest):                                  # mutación: la aprobación no se retira al usarla
            with self._lock:
                self._purge()
                return digest in self._ok
    fallos = prop_aprobaciones(lambda ttl, reloj: Mutante(ttl=ttl, clock=reloj), _rng("aprobaciones"))
    assert any("dos veces" in f for f in fallos)


def test_la_propiedad_de_aprobaciones_FALLA_si_la_aprobacion_no_caduca():
    class Mutante(perm.ApprovalStore):
        def _purge(self):                                           # mutación: sin caducidad
            return None
    fallos = prop_aprobaciones(lambda ttl, reloj: Mutante(ttl=ttl, clock=reloj), _rng("aprobaciones"))
    assert any("esperado vigente=False" in f or "no caduca" in f for f in fallos)
