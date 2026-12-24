# Architecture

A short tour of the code. For the threat model and what has been tested on each system, see [architecture, threats and platforms](arquitectura/README.md) (Spanish).

## The pieces

```mermaid
flowchart LR
    UI["Interface<br/>SolidJS in a native window"] -- "HTTP and SSE,<br/>session token" --> API["Backend<br/>FastAPI on 127.0.0.1"]
    CLI["andromeda command"] --> API
    API -- "local HTTP" --> OLL["Ollama<br/>separate process"]
    API --> DB[("SQLite and files<br/>on your disk")]
    API -- "with permission" --> CH["Child processes<br/>commands, MCP connectors"]
```

- **Desktop:** `desktop.py` starts the backend on the first free port from 8771 to 8775 and opens the window.
- **Server and Docker:** the backend listens on port 8000.
- **Models:** Ollama runs them, one language model at a time.

## Layers

Backend packages in `backend/app` depend on each other in one direction only. `scripts/import_graph.py` checks it.

| Layer | Packages | Job |
|---|---|---|
| Routes | `routes` | The local API. No business logic |
| Control plane | `control_plane` | Sessions, runs and decisions |
| Harness | `harness` | The agent's loop and its turns |
| Execution | `execution`, `environments`, `vision` | Tools, file generators and visual checks |
| Providers and data | `providers`, `data` | Access to models, and local storage |

`scripts/arch_guard.py` adds rules that CI enforces. For example, a route can't run a tool, and any module that runs one has to ask the permission layer first.

## From a message to an answer

1. Signals such as length, images and difficulty decide which installed models can do the job, and which one is the best fit.
2. The prompt is built with a stable beginning, so the model can reuse its cache, and a token budget for each part.
3. The model answers or proposes a tool call.
4. The permission layer allows it, denies it or asks you.
5. After a command, Andromeda checks whether it left files that other programs run on their own, such as git hooks. It switches them off and asks you.
6. The result returns to the model as untrusted data, with a size limit, and the loop continues.

Diagrams: [request](flows/1-peticion-respuesta.md), [permissions](flows/2-permisos.md), [context](flows/3-contexto.md) and [routing](flows/4-enrutado.md) (Spanish).

## Where things are

| Path | Contents |
|---|---|
| `backend/app` | The backend |
| `backend/prompts` | System prompts, versioned |
| `frontend/src` | The interface |
| `cli` | The `andromeda` command |
| `config` | Model catalogue, policies, skills and plugins |
| `tests`, `eval` | Automated tests, and evaluations of models and safety |
| `packaging`, `deploy` | Installers, and Docker, Kubernetes and monitoring |
| `vscode-extension` | Extension preview, source only |

## Decisions

The reasons behind the main choices are in [docs/adr](adr), for example [FastAPI](adr/ADR-001-fastapi-vs-flask.md), [SolidJS](adr/ADR-002-solidjs-vs-react.md) and the [hardware tiers](adr/ADR-004-hardware-tiers.md) (Spanish).
