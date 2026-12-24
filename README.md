<div align="center">

<img src="docs/media/banner.png" alt="Andromeda 1.2. Intelligence that stays yours." width="100%">

# Andromeda Lite

**An AI workspace that runs on your own computer.**<br>
Chat, a coding agent and seven environments for real files, on local models. Open source.

[![CI](https://github.com/PauAlonsoRacero/andromeda-lite/actions/workflows/ci.yml/badge.svg)](https://github.com/PauAlonsoRacero/andromeda-lite/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/PauAlonsoRacero/andromeda-lite?display_name=tag)](https://github.com/PauAlonsoRacero/andromeda-lite/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.13%2B-3776AB)
![Platforms](https://img.shields.io/badge/macOS%20%7C%20Windows%20%7C%20Linux-lightgrey)

[Install](#install) · [What's new in 1.2](#whats-new-in-12) · [Numbers](#12-in-numbers) · [User guide](docs/guia/en/README.md) · [Changelog](CHANGELOG.md)

[English](README.md) · [Español](README.es.md)

</div>

<!-- VIDEO SLOT.
     On github.com: edit this file, drag the .mp4 into the editor (100 MB at most, 10 MB on a free plan) and GitHub inserts
     a link to the uploaded video. Put that link alone on its own line, in place of the <p> below.
     On YouTube: replace the <p> with
     [![Watch Andromeda 1.2](docs/media/video-cover.png)](https://youtu.be/VIDEO_ID)
     and change "Video coming soon" in docs/media/generar_graficos_readme.py. -->
<p align="center">
  <img src="docs/media/video-cover.png" alt="Introducing Andromeda 1.2. Video coming soon." width="880">
</p>

> **Status: <!-- version:series -->1.2.x<!-- /version --> beta.** Installers are not signed yet, and most testing so far is on Linux. The [known limits](#known-limits) say what has not been tried.

## What it is

Andromeda runs language models through [Ollama](https://ollama.com) on your machine and adds what a chat window lacks:

- **Chat** with charts, files, memory you can open and edit, and a model picked for each message.
- **Andromeda Code**, a coding agent that shares the work between specialists and asks before it does anything risky.
- **Seven environments** to create and edit documents, slides, spreadsheets, designs, whiteboards, data dashboards and web pages.
- **A terminal command** with the same engine and the same permissions, for scripts and CI.

Your prompts are answered on your computer. Web search, opening a page with `fetch_url`, remote connectors, model downloads and the update check use the network only when you use or enable them, and *No network* mode blocks them all.

Six interface languages: English, Spanish, German, Chinese, French and Catalan.

<p align="center">
  <img src="docs/media/shot-chat.jpg" alt="Chat with two charts: euro area inflation and the ECB deposit rate" width="880">
</p>

## What's new in 1.2

### Environments

Ask for a presentation and you get a presentation, not text about one. Each environment is a real editor, and Andromeda works inside it with you.

| Slides | Data |
|:--:|:--:|
| <img src="docs/media/shot-slides.jpg" alt="A slide deck open in the slides environment" width="430"> | <img src="docs/media/shot-data.jpg" alt="A sales dashboard with figures and charts" width="430"> |
| **Documents** | **Whiteboard** |
| <img src="docs/media/shot-document.jpg" alt="A quarterly report open in the document environment" width="430"> | <img src="docs/media/shot-whiteboard.jpg" alt="A mind map on the whiteboard" width="430"> |

- **Outline first.** Reorder the sections, change their layouts, then create. The result is reviewed before it is saved.
- **Edit by asking, or by hand.** Change one part or the tone of the whole file. Every change can be undone.
- **Your files, still your files.** Change an existing Word, PowerPoint or Excel file, and export to Office, PDF, Markdown, CSV, Excalidraw, HTML and more.
- **Your look.** Nine themes, a brand taken from one of your Office files, or a `DESIGN.md` the project has to follow.
- **Only with my sources.** Every figure is looked up in your files and cited by page or cell. If it isn't there, it doesn't appear.
- **Create from this.** Turn what's open into a two-voice audio summary, a calculator, a dashboard, flashcards or a quiz.

Details: [environments in 1.2](docs/entornos.md) (Spanish).

### Andromeda Code

Describe the change. The main chat answers simple questions itself and splits bigger jobs between five agents: Explorer, Researcher, Planner, Coder and Reviewer.

<p align="center">
  <img src="docs/media/shot-code.jpg" alt="Andromeda Code: the Explorer reads the code, the Coder makes two changes and runs the tests" width="880">
</p>

- **It checks its own work.** It looks for bugs, opens changed pages in a real browser at desktop and phone size, and asks a reviewer that sees only the diff.
- **You set the limits.** Choose *Ask*, *Accept edits*, *Automatic* or *Plan only*, and add your own allow and deny rules.
- **Threads for parallel work.** Each has its own messages and review, and can have its own copy of the repository.
- **One click back.** Undo a turn and the folder returns to how it was.

Details: [how Andromeda Code works](docs/code-orquestador.md) (Spanish).

### Skills and plugins

Skills teach Andromeda how to do a job well: review code, analyse data, write a Word file. 1.2 includes **146**, and picks the ones each task needs.

- The 62 core skills pass a strict linter. `andromeda skill ablate` compares a skill on and off with your own model, and grants a *verified* seal only if it helps. The six rebuilt core skills are still waiting for that measurement.
- Plugins declare exact permissions and run a smoke test when you turn them on. Unsigned connectors stay blocked.
- Bring your setup from Claude, Codex, Gemini or Cursor with `andromeda import`.

Details: [skills and plugins](docs/guia-plugins-y-skills.md) · [catalogue](docs/catalogo-skills.md) (Spanish).

### CLI first

What the app does, you can script. The command starts the engine by itself if the app is closed, uses the same permissions, and returns clean JSON and stable exit codes.

```bash
andromeda -p "summarise these notes" --output-format json < notes.txt
andromeda run "fix the failing test" --approval accept-edits --max-turns 20
andromeda env create plan.json --theme tech_slate    # slides from a plan, no model needed
andromeda env export <id> --out results.pptx
andromeda doctor                                     # what works and what doesn't
```

It also works in the other direction. The agent uses the tools you already have, such as `git`, `gh`, `docker`, `kubectl`, `aws`, `az` and `gcloud`, with a safety profile for each. Editors and other assistants can connect through `andromeda acp` and `andromeda mcp-serve`.

Details: [command line guide](docs/cli.md) (Spanish).

### A new engine inside

1.2 reorganises the backend into layers that depend on each other in one direction only, and a script checks it.

```mermaid
flowchart TB
    APP["Desktop app"] --> API
    CLI["Terminal, editors, MCP"] --> API
    API["Routes<br/>local API on 127.0.0.1"] --> CP["Control plane<br/>permissions, policies, jobs"]
    CP --> H["Harness<br/>agents, context, checks"]
    H --> EX["Execution<br/>tools, sandbox"]
    H --> PR["Providers<br/>Ollama"]
    H --> DA["Data<br/>memory, files"]
    H --> EN["Environments<br/>and vision"]
```

- **One gate for every action.** The model proposes, and the permission layer decides, whether the request comes from the app, the terminal or an agent.
- **Context that stays small.** Long results go to disk with an extract in the conversation, command output is condensed, and the start of each prompt stays the same so the model can reuse its cache.
- **Isolated commands.** On Linux with bubblewrap, commands write only inside the project, with no network and no view of your home folder. This is **not** a virtual machine.

Details: [architecture, threats and platforms](docs/arquitectura/README.md) (Spanish).

## 1.2 in numbers

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/chart-in-numbers-dark.png">
    <img src="docs/media/chart-in-numbers-light.png" alt="12,735 automated tests, 1,022 API operations, 66 agent tools, 146 built-in skills, 7 environments and 6 interface languages" width="820">
  </picture>
</p>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/chart-memory-speed-dark.png">
    <img src="docs/media/chart-memory-speed-light.png" alt="Memory search time, 1.1 against 1.2: 14.8 to 1.3 ms with 500 memories, 56.3 to 4 ms with 2,000 and 146.6 to 10.5 ms with 5,000" width="820">
  </picture>
</p>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/chart-tokens-dark.png">
    <img src="docs/media/chart-tokens-light.png" alt="Command output removed before it reaches the model: passing tests 99%, linter 96%, git diff 83%, file list 75%, search 69%" width="820">
  </picture>
</p>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/chart-context-reuse-dark.png">
    <img src="docs/media/chart-context-reuse-light.png" alt="Tokens reread in a simulated Andromeda Code task: 54% fewer with a 32k context, 60% fewer with 65k and 31% fewer with 196k" width="820">
  </picture>
</p>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/chart-tests-dark.png">
    <img src="docs/media/chart-tests-light.png" alt="Backend tests: 1,273 in 1.1 and 12,735 in 1.2" width="820">
  </picture>
</p>

**Tried on a real Mac.** On a MacBook Pro M4 Max with 48 GB, Andromeda Code in automatic mode fixed a bug, added a feature with tests and made a change across two files. The three small jobs took 73 seconds in total with `nemotron-3.5-lightning:30b`, and all three passed checks the model never saw. It was a single run.

The data behind each chart, and how it was obtained, is in [`readme_datos.json`](docs/media/readme_datos.json).

## Install

You need [Ollama](https://ollama.com/download) and a model. `ollama pull qwen3.5:4b` is a light one to start with. It works without a graphics card, but slowly.

<details open>
<summary><b>macOS</b></summary>

1. Download the `.zip` from the [latest release](https://github.com/PauAlonsoRacero/andromeda-lite/releases) and check it against `SHA256SUMS` with `shasum -a 256`.
2. Unzip it and move **Andromeda** to **Applications**.
3. Open it. The app isn't signed yet, so macOS will block it the first time. Go to **System Settings → Privacy & Security** and choose **Open Anyway**.

</details>

<details>
<summary><b>Windows (beta)</b></summary>

1. Download the `.exe` from the [latest release](https://github.com/PauAlonsoRacero/andromeda-lite/releases) and check it against `SHA256SUMS` with `Get-FileHash`.
2. Install Ollama if you don't have it, then run the file. The installer does not include Ollama.
3. The installer isn't signed yet, so SmartScreen will warn you. Choose **More info**, then **Run anyway**.

</details>

<details>
<summary><b>Linux and from source</b></summary>

You need Python 3.13 or 3.14, Node 22.12 or later, and Git.

```bash
git clone https://github.com/PauAlonsoRacero/andromeda-lite.git
cd andromeda-lite
python3 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements-desktop.txt
(cd frontend && npm ci && npm run build)
python desktop.py
```

On Linux, run `bash packaging/install-linux.sh` as well. It installs bubblewrap, which isolates the commands the agent runs.

</details>

<details>
<summary><b>Docker</b></summary>

```bash
git clone https://github.com/PauAlonsoRacero/andromeda-lite.git
cd andromeda-lite
docker compose up -d --build
```

Then open <http://localhost>. More in [INSTALL.md](INSTALL.md).

</details>

**Terminal command:** run `cli/install-cli.sh`, or `cli\install-cli.ps1` on Windows, then `andromeda doctor`.

**Coming from 1.1?** Chats, memory and settings move over by themselves, and a copy is made first.

## ⚡ AI power

Andromeda picks one of your installed models for each message: a small one for a greeting, a larger one for a hard problem. There are four levels, limited by what your computer can run. You can also choose a model yourself. Forcing a model turns automatic power off until you go back to *Auto*.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/chart-models-dark.png">
    <img src="docs/media/chart-models-light.png" alt="Chat models in the library by memory: 7 up to 8 GB, 4 from 8 to 16 GB, 8 from 16 to 30 GB and 3 over 30 GB" width="820">
  </picture>
</p>

**Settings → LLM settings** shows which ones fit your computer. Models of about 4B or less make more mistakes with tools.

## Privacy and security

- **Local by default.** There is no outgoing telemetry. **Settings → Privacy** lists each connection that left your computer, why and to which server.
- **You approve actions.** By default, overwriting a file shows the difference first. Each turn can be undone.
- **Outside content is untrusted.** Web pages, files and connector results are treated as data, never as instructions.
- **Data is not encrypted on disk.** Use your system's disk encryption. Backups can have a password.

Found a vulnerability? Report it privately: [SECURITY.md](SECURITY.md).

## Known limits

- 1.2 has been tested on Linux and Chromium. The macOS and Windows windows, and command isolation on those systems, have not been fully tested. The install steps are not yet verified on a clean machine.
- Automated tests use a simulated model. Results depend on the model you install.
- Web research, local voices and files opened in the real Office apps need more testing.
- The CI badge covers Linux and Windows, not macOS. The macOS checks run in [CI macOS](https://github.com/PauAlonsoRacero/andromeda-lite/actions/workflows/ci-macos.yml): GitHub often has no Mac free to run them, and on its slower Macs some tests still run out of time.
- The Windows installer is a beta: part of the automated tests still fail there. Windows offers only partial isolation, so the agent does not run commands on it unless you turn that on yourself.
- The integrated terminal is not available on Windows. The VS Code extension is a preview, available as source only.
- The Catalan interface is machine-translated.

## Lite and Pro

This repository is **Lite**: free, MIT licensed, with one local model working at a time. **Pro** is a separate commercial edition for several models in parallel, fine-tuning and teams. See [where the line is](docs/FRONTERA-LITE-PRO.md) (Spanish).

## Develop

```bash
pip install --require-hashes -r backend/locks/dev-linux.txt   # or dev-macos.txt, dev-windows.txt
andromeda test fast                                           # only the tests your change affects
andromeda test full                                           # everything, browser included
```

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request. For bugs and questions, open an [issue](https://github.com/PauAlonsoRacero/andromeda-lite/issues).

## License

[MIT](LICENSE). Third-party licences are in [NOTICE](NOTICE) and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

<div align="center">

Built by [Pau Alonso](https://github.com/PauAlonsoRacero)

<sub>Andromeda is an independent project, not affiliated with or endorsed by the products it connects to.</sub>

</div>
