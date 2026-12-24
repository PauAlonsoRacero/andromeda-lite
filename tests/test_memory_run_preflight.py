"""eval/memory/run.py --mode ollama no debe etiquetar como «embeddings reales» una ejecución sin el modelo instalado
(30-nov: qwen3-embedding y bge-m3 no estaban y salió 0,9 «real» con búsqueda por palabras)."""
import importlib.util
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("mem_run", RAIZ / "eval" / "memory" / "run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)


def test_modelo_pedido_ausente_da_error_con_comando():
    msg = run.modelo_embeddings_ausente("http://x", "qwen3-embedding", tags=["nomic-embed-text:latest", "gemma3:27b"])
    assert msg and "ollama pull qwen3-embedding" in msg and "nomic-embed-text:latest" in msg


def test_modelo_instalado_con_o_sin_etiqueta():
    assert run.modelo_embeddings_ausente("http://x", "bge-m3", tags=["bge-m3:latest"]) is None
    assert run.modelo_embeddings_ausente("http://x", "bge-m3:567m", tags=["bge-m3:567m"]) is None


def test_sin_modelo_pedido_basta_uno_conocido():
    assert run.modelo_embeddings_ausente("http://x", None, tags=["nomic-embed-text:latest"]) is None
    assert run.modelo_embeddings_ausente("http://x", None, tags=["gemma3:27b"])
