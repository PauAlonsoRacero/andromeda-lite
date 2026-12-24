# Contributing to Andromeda Lite

Thanks for your interest. Bug reports, fixes, documentation and translations are all welcome, in English or Spanish. By taking part you agree to follow the [code of conduct](CODE_OF_CONDUCT.md).

## Reporting a bug

Use the [bug report form](https://github.com/PauAlonsoRacero/andromeda-lite/issues/new/choose). The output of `andromeda doctor` helps a lot. Report security problems privately, as [SECURITY.md](SECURITY.md) explains.

## Setting up

You need Python 3.13 or 3.14, Node 22.12 or later, Git and [Ollama](https://ollama.com/download).

```bash
git clone https://github.com/PauAlonsoRacero/andromeda-lite.git
cd andromeda-lite
python3 -m venv .venv && source .venv/bin/activate
pip install --require-hashes -r backend/locks/dev-linux.txt   # or dev-macos.txt, dev-windows.txt
(cd frontend && npm ci && npm run build)
```

Build the interface before running the tests: some of them read `frontend/dist`. To open the desktop window, install `backend/requirements-desktop.txt` too and run `python desktop.py`.

[docs/architecture.md](docs/architecture.md) explains how the code is organised, and the [documentation index](docs/README.md) lists the rest.

## Checks

```bash
python scripts/turbotest.py fast                      # only the tests your change affects
python scripts/turbotest.py full                      # everything, browser included
ruff check backend cli scripts tests eval
bandit -q -r backend/app -ll
python scripts/arch_guard.py --check                  # architecture rules
python scripts/check_docs.py                          # links and version in the docs
(cd frontend && npm run lint && npm run build && npm test)
```

CI runs these and more on every pull request.

## Pull requests

1. For anything larger than a small fix, open an issue first so we can agree on the approach.
2. Create a branch from `main`. Keep one fix or feature per pull request.
3. Add a test that fails without your change.
4. Update `CHANGELOG.md` if users will notice.
5. Fill in the template, and say what you could not test.

## Rules that don't bend

- **Local by default.** Nothing uses the network without explicit permission.
- **The model never acts by itself.** Every action goes through the permission layer.
- **Outside content is data.** Web pages, files and connector results never carry instructions.
- **No secrets in logs or subprocesses.**
- **macOS, Windows and Linux.** A path or command for one system needs a branch for the others.
- **New dependencies need a reason**, and a licence compatible with MIT.

## Style

- Python: typed, small functions, comments only where the reason isn't obvious.
- Interface: SolidJS idioms. Every visible text exists in the six languages (`en`, `es`, `de`, `zh`, `fr`, `ca`).
- Much of the code and its comments are in Spanish. Either language is fine in new code; match the file you are editing.

## Scope

This repository is **Andromeda Lite**, the free edition with one local model working at a time. Several models in parallel, fine-tuning and team features belong to Pro, so pull requests that add them won't be merged here.

## Licence

By contributing you agree that your work is licensed under the [MIT License](LICENSE).
