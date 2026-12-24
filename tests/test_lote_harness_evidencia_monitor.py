"""Lote HARNESS-EVIDENCIA · T1: eval/monitor.py reconoce el proceso de inferencia REAL de Ollama.

Evidencia (banco del 24-nov en el Mac): con Ollama 0.40 el proceso que carga el modelo se llama `llama-server` (no `ollama runner`),
y el monitor dio rss del runner = 0 mientras el Mac estaba en 47,5/48 GB. Aquí se comprueba con `ps` y psutil falsos que:
`ollama serve`, `ollama runner`, `llama-server`, `ollama_llama_server` y un runner MLX (por nombre/cmdline o por ser hijo de ollama)
cuentan en el grupo «ollama», su RSS va a `runner_rss_mb`, se informa de los nombres vistos y del «footprint» si psutil lo da."""
import sys
from pathlib import Path
from types import SimpleNamespace

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from eval import monitor as mo  # noqa: E402

PS_NUEVO = """    1     0   0.0   1000 /sbin/launchd
  500     1  50.0 204800 /Applications/Ollama.app/Contents/Resources/ollama serve
  510   500 300.0 25165824 /Applications/Ollama.app/Contents/Resources/llama-server --model /blobs/sha256-x --port 50123
  520     1  10.0 1048576 /usr/local/bin/ollama_llama_server --model /y
  530   500  80.0 2097152 /opt/homebrew/bin/python3.12 -m mlx_lm.server --model z
  540   500   1.0   4096 /Applications/Ollama.app/Contents/Resources/helper-sin-nombre
  900     1  10.0  51200 /usr/bin/python3 -m pytest
  777     1  99.0  10000 /Applications/Safari.app/Contents/MacOS/Safari
  778     1  99.0  10000 /usr/bin/llama-ish-editor
"""


class Run:
    def __init__(self, tabla):
        self.tabla = tabla

    def __call__(self, cmd, timeout=3.0):
        k = " ".join(cmd)
        for p, v in self.tabla.items():
            if k.startswith(p):
                return v
        return 1, ""


def _sondas_ps(texto):
    s = mo.Sondas(run=Run({"ps -A": (0, texto)}), psutil_mod=None, plataforma="Darwin", which=lambda n: None, euid=501, pid_propio=900)
    s.ncpu = 16
    return s


def test_rol_inferencia_por_nombre():
    assert mo.rol_inferencia("ollama", "/x/ollama serve") == "servidor"
    assert mo.rol_inferencia("ollama", "/x/ollama runner --model m") == "runner"
    assert mo.rol_inferencia("llama-server", "/x/llama-server --model m") == "runner"
    assert mo.rol_inferencia("ollama_llama_server", "") == "runner"
    assert mo.rol_inferencia("python3", "python3 -m mlx_lm.server --model z") == "runner"
    assert mo.rol_inferencia("Safari", "/Applications/Safari.app/Contents/MacOS/Safari") is None
    assert mo.rol_inferencia("llama-ish-editor", "/usr/bin/llama-ish-editor") is None


def test_ps_llama_server_cuenta_como_runner_con_su_rss():
    g = _sondas_ps(PS_NUEVO).procesos()
    o = g["ollama"]
    # serve + llama-server + ollama_llama_server + mlx (hijo y por cmdline) + hijo sin nombre conocido
    assert o["n"] == 5
    runner_mb = (25165824 + 1048576 + 2097152 + 4096) / 1024
    assert o["runner_rss_mb"] == round(runner_mb, 2) and o["runner_rss_mb"] > 24000      # antes: 0
    assert "llama-server" in o["nombres"] and "ollama_llama_server" in o["nombres"] and "mlx_lm.server" in o["nombres"]
    assert "Safari" not in str(g) and "llama-ish-editor" not in str(g)


def test_psutil_footprint_y_nombres():
    class P:
        def __init__(self, pid, ppid, name, cmd, rss, foot=None):
            self.info = {"pid": pid, "ppid": ppid, "name": name, "cmdline": cmd.split()}
            self._rss, self._foot = rss, foot

        def cpu_percent(self, _):
            return 160.0

        def memory_info(self):
            return SimpleNamespace(rss=self._rss)

        def memory_full_info(self):
            return SimpleNamespace(rss=self._rss, footprint=self._foot) if self._foot is not None else SimpleNamespace(rss=self._rss)
    procs = [P(10, 1, "ollama", "/x/ollama serve", 2**28, 2**28), P(11, 10, "llama-server", "/x/llama-server --model m", 2**30, 30 * 2**30),
             P(5, 1, "python3", "python3 x", 2**20)]
    ps = SimpleNamespace(process_iter=lambda attrs: procs, cpu_percent=lambda _: 1.0)
    s = mo.Sondas(run=Run({}), psutil_mod=ps, plataforma="Darwin", which=lambda n: None, euid=501, pid_propio=5)
    s.ncpu = 16
    o = s.procesos()["ollama"]
    assert o["runner_rss_mb"] == 1024.0 and o["runner_footprint_mb"] == 30720.0     # el footprint ve la memoria Metal compartida
    assert o["nombres"] == ["llama-server", "ollama"]


def test_resumen_informa_nombres_y_footprint():
    s = _sondas_ps(PS_NUEVO)
    m = mo.Monitor(1.0, sondas=s, powermetrics="no", reloj=lambda: 5.0)
    m.muestrear()
    r = m.resumen(0.0, 10.0)
    assert r["rss_ollama_runner_pico_mb"] > 24000
    assert "llama-server" in r["procesos_inferencia_vistos"]
