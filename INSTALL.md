# Andromeda Lite — Installation

> **Just want to use it?** Grab the installer for your OS from the
> [Releases page](../../releases) and install [Ollama](https://ollama.com/download),
> which is not included. The Windows installer is a beta. This document is for running from source or Docker.

Two ways to run Andromeda Lite: **Docker** (recommended, everything in containers) or **from source** (for development). In both cases, Ollama runs on your host machine.

## Requirements

- [Ollama](https://ollama.com) installed and running on your machine
- For Docker: [Docker Desktop](https://www.docker.com/products/docker-desktop/)
- For source: Python 3.13+ (3.14 supported) and Node 22.12+ (see `frontend/package.json` engines)
- A machine that can run a local model. CPU-only works but is slow; a GPU with 8 GB+ VRAM is recommended.

---

## Option A — Docker (recommended)

### 1. Pull a model with Ollama

```bash
ollama pull qwen3.5:4b       # low range: light, fast — good starting point
# or, if you have more memory (see "Model ranges" below):
ollama pull qwen3.5:9b
```

### 2. Clone and start

```bash
git clone https://github.com/PauAlonsoRacero/andromeda-lite.git
cd andromeda-lite
docker compose up -d
```

Docker builds the backend and frontend and starts them. The backend reaches Ollama on your host through `host.docker.internal`.

### 3. Open the app

Go to `http://localhost` in your browser. Pick the model you pulled and start chatting.

To stop: `docker compose down`.

---

## Option B — From source (development)

### 1. Pull a model

```bash
ollama pull qwen3.5:4b
```

### 2. Backend

```bash
cd andromeda-lite/backend
pip install -r requirements.txt          # o, reproducible: pip install --require-hashes -r locks/server-linux.txt (macos / windows)
uvicorn app:create_app --factory --port 8000
```

**Linux (optional but recommended):** `bash packaging/install-linux.sh` installs `bubblewrap`, which isolates `run_command` (writes only inside the project, no network, can't see your home folder), then runs `andromeda doctor`. The "Command isolation" line should say bubblewrap. Without it everything works; commands just run with your permissions.

### 3. Frontend (in another terminal)

```bash
cd andromeda-lite/frontend
npm install
npm run dev
```

Open the URL Vite prints (usually `http://localhost:5173`).

---

### Which Python? (macOS and Linux)

Use **Python 3.13 or 3.14** (`brew install python@3.13`); the dependency locks target 3.13 and CI also tests 3.14. The helper scripts
(`scripts/macos_smoke.sh`, `build_macos_app.command`) pick the best interpreter automatically through `scripts/pick_python.sh`, warn you if only
an untested version is available, and `scripts/macos_smoke.sh` creates `backend/.venv` with `requirements-dev.txt` by itself when the dependencies are missing.
`python scripts/check_imports.py` lists which dependencies (critical and optional: voice, extras, desktop window, e2e) cannot be imported.

If you have two Ollama installs (the app and Homebrew's), stop one: `scripts/macos_smoke.sh` warns about it and about mismatched client/server versions.

## Local voice dictation and voice chat

Dictation (Settings → Voice) needs the `faster-whisper` engine **and** a speech model that the app downloads with your consent.
- From source: `pip install -r backend/requirements-voice.txt` (adds ~100 MB).
- The desktop installer includes the voice engine by default (`ANDROMEDA_NO_VOICE=1 pyinstaller build_desktop.spec --noconfirm` builds a lighter one without it).

## How models work

Andromeda Lite uses a single model (the "generalist") with **four power levels** (low / mid / high / ultra). The linear orchestrator picks the level automatically based on the complexity of your prompt, capped by what your hardware can run and which models you've actually pulled.

You can map each level to a different model in `config/specialists.yaml`, or just pull one model and let it handle everything. Anything you `ollama pull` is detected automatically — no need to edit config files for a model to appear.

### Model ranges

Every catalog model has a **range** computed from the memory it needs at an 8k context (weights + KV cache + margin; an estimate,
see `backend/app/core/model_gamas.py`). Settings → AI models and the start screen show your computer's range and each model's.

| Range | Memory at 8k | Typical computer | Recommended (new generation) |
|---|---|---|---|
| Low | ≤ 8 GB | 8 GB GPU, 8–16 GB RAM | `qwen3.5:4b`, `phi4-mini:3.8b`, `ministral-3:3b`, `granite4.1:3b`, `bonsai-2:9b`, `qwen3.5:9b`, `mimo-v2.6:9b` |
| Mid | 8–16 GB | 12–16 GB GPU, 16–24 GB Mac | `gemma4:12b`, `ministral-3:14b`, `qwen3-vl:8b` |
| High | 16–30 GB | 24–32 GB GPU, 32–48 GB Mac | `gpt-oss:20b`, `gemma4:31b`, `qwen3.8:27b`, `devstral-small-2:24b`, `lfm2.5:24b`, `qwen3.6:35b-a3b`, `laguna-xs.2`, `flint:40b` |
| Extreme | > 30 GB | 64 GB+ (48 GB Mac: no headroom) | `flint-1.1:40b-a2b`, `nemotron3:33b` |

Only `gemma4:12b` (and a few others) have been measured on our benchmark; the rest are marked **not measured** until you run
`python -m eval.evaluar --candidatos`. Older generations (gemma3, phi3.5, qwen2.5/qwen3, llama3.x, mistral…) are **legacy**: they keep
working with their measurements if installed, but are no longer recommended or used as defaults.

---

## Offline use ("No network" mode)

Andromeda Lite can run with no internet at all: chat and agent with your local Ollama model, memory, documents and projects keep working.

1. **Before going offline**, pull the models you need (`ollama pull <model>`) and install the voices you want; downloads need a connection.
2. **Turn it on:** Settings → "No network" (`andromeda_offline_mode`), or switch off outbound network access (`andromeda_network_egress`).
   Every outbound call Andromeda makes itself (web search, `fetch_url`, update check, cloud models, remote MCP, mail/Telegram, trace export)
   passes through the transport guard (`core/netpolicy.py`) and is refused before any socket is opened. Ollama on `localhost` is not
   affected by the guard.
3. **What is unavailable** is listed in one place: `app.core.offline_diag.report()` (functions that need a network, what still works,
   and the outbound attempts that were refused: purpose and host only).
4. **Prove it:** `pytest tests/test_and31_offline_red_cortada.py` runs a local task with every non-loopback socket blocked
   (fixture `sin_red` in `tests/conftest.py`) and checks that nothing tried to leave. Honest limit: the guard covers Andromeda's own
   code, not third-party libraries or subprocesses that open their own sockets; for a hard guarantee also disconnect the machine
   or use a firewall rule.

## Troubleshooting

- **"Ollama not reachable"** — make sure `ollama serve` is running (`ollama list` should work). On Docker, the backend expects Ollama on the host at port 11434.
- **The app loads but answers fail** — check `GET /api/health/diagnose`, which reports each part of the chain (Ollama, models, specialists).
- **Slow responses on CPU** — that's expected without a GPU. Use a low-range model like `phi4-mini:3.8b` or `qwen3.5:4b`.

For more detail, see the [README](README.md).
