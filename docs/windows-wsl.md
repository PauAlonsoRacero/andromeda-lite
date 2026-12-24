# Runtimes de conectores MCP: nativo, Docker y WSL (P31 · P38)

Por defecto todo conector corre **nativo** (proceso hijo con entorno mínimo, grupo propio y sin `os.environ`).
Los otros runtimes son opcionales y se piden por conector en `mcp_servers.yaml`:

```yaml
servers:
  fs-docker:
    runtime: docker            # docker o podman (el primero que exista)
    image: ghcr.io/org/mcp-fs@sha256:<64 hex>   # obligatorio por digest; una etiqueta (:latest) se rechaza
    args: ["--root", "/workspace"]
    write: false               # true solo tiene efecto si además el usuario lo aprueba (write_approved)
    network: none              # none | allowlist (red propia del conector)
  git-wsl:
    runtime: wsl               # solo Windows
    distro: andromeda-sandbox
    command: ["npx", "-y", "@modelcontextprotocol/server-git@2025.8.21"]
```

## Docker / Podman
`--rm --read-only --cap-drop ALL --security-opt no-new-privileges --pids-limit 128 --memory 512m --cpus 1 --user 65534:65534
--tmpfs /tmp --network none`, workspace en `:ro`, secretos como `-e NOMBRE` (el valor solo existe en el entorno del proceso
docker de ESE conector). Al desconectar: `kill` + `rm -f` del contenedor.
**Riesgo:** el socket de Docker (`/var/run/docker.sock`) equivale a root en el host. Andromeda rechaza cualquier montaje que
lo incluya. Docker Desktop en macOS/Windows añade una VM: el aislamiento es mayor, el arranque más lento.

## WSL (Windows)
`wsl.exe -d <distro> -- env -i PATH=<mínimo> HOME=/tmp LANG=C.UTF-8 <comando>`: nada del entorno de Windows entra en la
distro. Las rutas del workspace se traducen (`C:\x` → `/mnt/c/x`). Recomendado: una distro dedicada `andromeda-sandbox`
con usuario sin privilegios; si la distro monta `/mnt/c`, el conector puede ver tu disco: desactiva `automount` en
`/etc/wsl.conf` de esa distro si no lo necesitas. Con `networkingMode=NAT` el 127.0.0.1 de WSL no es el de Windows.
`andromeda doctor` muestra distros y modo de red.

Windows nativo: `npx`/`npm` son `.cmd`; se lanzan con `cmd.exe /c` y **cada argumento se valida** (sin `& | < > ^ % !`).

No probado en Windows real ni con Docker real en este entorno: los tests usan lanzadores simulados.
