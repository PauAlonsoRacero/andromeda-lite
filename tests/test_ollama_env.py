"""§4.3-3 — entorno de `ollama serve` (sólo si lo lanza Andromeda) y pasos por sistema operativo si ya corre."""
from app.core.inference_tuning import launch_env, server_env_steps


def test_flash_attention_solo_con_nvidia_y_no_pisa_al_usuario():
    assert launch_env({}, has_nvidia=False) == {"OLLAMA_KV_CACHE_DISK_SIZE": "0"}
    assert launch_env({"OLLAMA_KV_CACHE_DISK_SIZE": "20GiB"}, has_nvidia=False)["OLLAMA_KV_CACHE_DISK_SIZE"] == "20GiB"
    assert launch_env({}, has_nvidia=True)["OLLAMA_FLASH_ATTENTION"] == "1"
    assert launch_env({"OLLAMA_FLASH_ATTENTION": "0"}, has_nvidia=True)["OLLAMA_FLASH_ATTENTION"] == "0"


def test_kv_cache_es_opt_in_y_exige_flash_attention():
    assert "OLLAMA_KV_CACHE_TYPE" not in launch_env({}, has_nvidia=True)
    assert launch_env({"ANDROMEDA_OLLAMA_KV_CACHE_TYPE": "q8_0"}, has_nvidia=True)["OLLAMA_KV_CACHE_TYPE"] == "q8_0"
    assert "OLLAMA_KV_CACHE_TYPE" not in launch_env({"ANDROMEDA_OLLAMA_KV_CACHE_TYPE": "q8_0"}, has_nvidia=False)
    assert "OLLAMA_KV_CACHE_TYPE" not in launch_env({"ANDROMEDA_OLLAMA_KV_CACHE_TYPE": "f16"}, has_nvidia=True)
    assert launch_env({"ANDROMEDA_OLLAMA_KV_CACHE_TYPE": "q8_0", "OLLAMA_KV_CACHE_TYPE": "q4_0"}, has_nvidia=True)["OLLAMA_KV_CACHE_TYPE"] == "q4_0"


def test_pasos_por_sistema():
    env = {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0"}
    mac = server_env_steps(env, "darwin")
    assert "launchctl setenv OLLAMA_FLASH_ATTENTION 1" in mac and "launchctl setenv OLLAMA_KV_CACHE_TYPE q8_0" in mac
    win = server_env_steps(env, "win32")
    assert any("OLLAMA_FLASH_ATTENTION = 1" in p for p in win) and any("variables de entorno" in p.lower() for p in win)
    lin = server_env_steps(env, "linux")
    assert 'Environment="OLLAMA_FLASH_ATTENTION=1"' in lin and any("systemctl restart ollama" in p for p in lin)
    assert server_env_steps({}, "linux") == []
