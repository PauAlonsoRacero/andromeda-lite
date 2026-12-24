"""SEC-04 (Plan Maestro v10, G-013): ÚNICA lista de rutas sensibles de la carpeta personal.

La consumen el aislamiento de comandos (agent/sandbox.py), el de los CLI (mcp/cli_runner.py) y el selector de carpetas de
Code (code/folders.py). Añadir una ruta aquí la protege en todos a la vez; no se crean listas paralelas.

Las rutas son relativas a la carpeta personal y usan `/`. Negar una carpeta que no existe no tiene coste.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

SENSITIVE_HOME = (
    # Claves y credenciales de sistema y nube
    ".ssh", ".aws", ".gnupg", ".kube", ".docker", ".config/gcloud", ".azure", ".oci", ".terraform.d",
    ".netrc", ".npmrc", ".pypirc", ".config/gh", ".git-credentials", ".config/op", ".config/rclone",
    # Bases de datos
    ".pgpass", ".my.cnf",
    # Llaveros
    "Library/Keychains", ".local/share/keyrings", ".password-store",
    # Historial de la terminal
    ".bash_history", ".zsh_history",
    # Navegadores, correo y mensajería (macOS)
    "Library/Cookies", "Library/Application Support/Google/Chrome", "Library/Application Support/Firefox", "Library/Safari",
    "Library/Messages", "Library/Mail", "Library/Application Support/Slack", "Library/Application Support/discord",
    "Library/Group Containers", "Library/Containers",
    # Application Support de Claude (app de escritorio) y de VS Code: sesiones, tokens y secretos de extensiones
    "Library/Application Support/Claude", "Library/Application Support/Code", ".config/Claude", ".config/Code",
    # Navegadores (Linux)
    ".mozilla", ".config/google-chrome", ".config/chromium",
    # Datos de Andromeda (token de sesión, memoria) y claves de Ollama
    ".andromeda", ".ollama",
    # CORE-01: la carpeta ESTÁNDAR de datos (la que usa la app de escritorio): runtime.json con el token, secretos, memoria
    "Library/Application Support/Andromeda", ".local/share/Andromeda", "AppData/Roaming/Andromeda",
    # Tokens de conectores MCP remotos (mcp-remote) y de otros asistentes de IA
    ".mcp-auth", ".claude", ".claude.json", ".codex", ".gemini", ".cursor", ".copilot", ".config/github-copilot",
    # Windows (relativas a %USERPROFILE%)
    "AppData/Roaming/gcloud", "AppData/Roaming/GitHub CLI", "AppData/Roaming/Microsoft/Credentials",
    "AppData/Roaming/Microsoft/Protect", "AppData/Local/Microsoft/Credentials", "AppData/Local/Google/Chrome/User Data",
    "AppData/Local/Microsoft/Edge/User Data", "AppData/Roaming/Mozilla/Firefox", "AppData/Roaming/Slack",
    "AppData/Roaming/discord", "AppData/Roaming/rclone", "AppData/Roaming/postgresql", "AppData/Roaming/Claude",
    "AppData/Roaming/Code",
    # DBG-025: más credenciales de herramientas, historiales de intérpretes y perfiles de navegadores/mensajería/gestores
    ".vault-token", ".config/doctl", ".cargo/credentials", ".cargo/credentials.toml", ".m2/settings.xml",
    ".gradle/gradle.properties", ".yarnrc.yml", ".config/pip", ".nuget/NuGet",
    ".python_history", ".psql_history", ".mysql_history", ".sqlite_history", ".node_repl_history", ".local/share/fish/fish_history",
    "Library/Application Support/BraveSoftware", "Library/Application Support/Microsoft Edge", "Library/Application Support/Arc",
    "Library/Application Support/Vivaldi", "Library/Application Support/com.operasoftware.Opera",
    "Library/Application Support/Signal", "Library/Application Support/1Password",
    ".config/BraveSoftware", ".config/microsoft-edge", ".config/Signal", ".config/1Password",
    "AppData/Local/BraveSoftware", "AppData/Roaming/Signal", "AppData/Roaming/1Password",
)

# DBG-031: nombres de archivo que son secretos DONDE estén (también dentro del proyecto, fuera de la carpeta personal).
SECRET_NAME_PATTERNS = (".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa", "id_rsa.*", "id_dsa", "id_ecdsa", "id_ed25519",
                        "credentials.json", ".netrc", ".git-credentials", "*.keystore", "*.jks")
SECRET_NAME_EXEMPT = (".env.example", ".env.sample", ".env.template", "*.pub", "*.pem.pub")


def is_secret_name(path) -> bool:
    """¿El NOMBRE del archivo es un secreto típico (.env, *.pem, id_rsa…)? Las plantillas (.env.example) no cuentan."""
    from fnmatch import fnmatchcase
    nombre = Path(str(path).replace("\\", "/")).name.lower()
    if any(fnmatchcase(nombre, p) for p in SECRET_NAME_EXEMPT):
        return False
    return any(fnmatchcase(nombre, p) for p in SECRET_NAME_PATTERNS)

# Archivos que se LEEN al abrir una terminal o usar git: leerlos es necesario (git falla si no puede leer .gitconfig), pero
# escribir en ellos es la forma clásica de dejar algo que se ejecute después. Solo se niega escribir.
SENSITIVE_HOME_WRITE = (".zshrc", ".zprofile", ".zshenv", ".zlogin", ".bashrc", ".bash_profile", ".profile",
                        ".gitconfig", ".config/fish/config.fish", "Library/LaunchAgents")

# Primer componente de cada ruta: para quien solo puede comparar nombres de carpeta.
TOP_LEVEL_NAMES = frozenset(s.split("/")[0] for s in SENSITIVE_HOME if s.startswith("."))


# ── Formas de texto (para quien solo ve una línea de comandos o un JSON de argumentos) ───────────────────────────
# Nombres que son secretos estén donde estén.
SECRET_FILE_NAMES = (".ssh", ".aws", ".gnupg", ".kube", ".netrc", ".npmrc", ".pypirc", ".git-credentials", ".pgpass", ".my.cnf",
                     ".mcp-auth", ".claude.json", ".password-store", "keyrings", ".config/gcloud", ".config/rclone", ".config/gh",
                     "AppData/Roaming/gcloud", "AppData/Roaming/Microsoft/Credentials", "AppData/Local/Microsoft/Credentials",
                     "AppData/Roaming/Microsoft/Protect")
# Carpetas que solo son secretas en la carpeta personal: dentro de un repositorio (`./.claude/`, `.codex/`) son configuración
# del proyecto y negarlas rompería el trabajo normal.
HOME_ONLY_NAMES = (".claude", ".codex", ".gemini", ".cursor", ".copilot", ".config/github-copilot", ".docker", ".azure", ".oci",
                   ".andromeda", ".ollama")


def text_pattern() -> str:
    r"""Expresión (sin compilar) que casa una ruta sensible dentro de un texto: un nombre de SECRET_FILE_NAMES en cualquier
    sitio, o uno de HOME_ONLY_NAMES justo después de ~/, $HOME/, %USERPROFILE%\ o /Users/<u>/, /home/<u>/, C:\Users\<u>\."""
    import re as _re
    sep = r"[/\\]"
    fin = r"(?=$|[/\\\s\"',\]])"

    def alt(nombres):
        return "|".join(_re.escape(n).replace("/", sep) for n in sorted(nombres, key=len, reverse=True))
    usuario = r"[^/\\\s\"']+"
    casa = (r"(?:~|\$HOME|\$\{HOME\}|%USERPROFILE%|/Users/" + usuario + r"|/home/" + usuario
            + r"|[A-Za-z]:[/\\]+Users[/\\]+" + usuario + r")[/\\]+")
    inicio = r"(?:^|[/\\\s\"'=\[])"
    return r"(?:" + inicio + r"(?:" + alt(SECRET_FILE_NAMES) + r")" + fin + r"|" + casa + r"(?:" + alt(HOME_ONLY_NAMES) + r")" + fin + r")"


def _partes(texto: str) -> list[str]:
    return [p for p in texto.replace("\\", "/").split("/") if p]


def is_sensitive(path, *, home=None, case_insensitive: bool | None = None) -> bool:
    """¿La ruta cae dentro de una ruta sensible de la carpeta personal? Resuelve enlaces simbólicos (un enlace del proyecto
    hacia ~/.aws cuenta) y compara sin distinguir mayúsculas donde el disco no las distingue (macOS, Windows)."""
    if case_insensitive is None:
        case_insensitive = sys.platform == "darwin" or os.name == "nt"
    casa = Path(home) if home is not None else Path.home()
    candidatos = {str(path)}
    try:
        candidatos.add(os.path.realpath(str(path)))
    except (OSError, ValueError):
        pass
    casas = {str(casa)}
    try:
        casas.add(os.path.realpath(str(casa)))
    except (OSError, ValueError):
        pass

    def norm(partes: list[str]) -> list[str]:
        return [p.lower() for p in partes] if case_insensitive else partes

    for c in candidatos:
        pc = norm(_partes(c))
        for h in casas:
            ph = norm(_partes(h))
            if pc[:len(ph)] != ph:
                continue
            resto = pc[len(ph):]
            for s in SENSITIVE_HOME:
                ps = norm(_partes(s))
                if resto[:len(ps)] == ps:
                    return True
    return False


def refuse_project_root(root, *, homes=None, data_dir=None, case_insensitive: bool | None = None) -> str | None:
    """AME-028: motivo para RECHAZAR `root` como carpeta de proyecto del aislamiento, o None si es aceptable.

    Se rechaza si `root` es igual o está contenido en una ruta sensible de la carpeta personal (~/.ssh, llaveros,
    perfiles de navegador…) o en la carpeta de datos de Andromeda (runtime.json con el token, secretos, memoria). Únicas
    excepciones: `<datos>/projects/<id>/files` y `<datos>/components/<tipo>/<id>`, espacios de trabajo de la app. La carpeta personal
    ENTERA como proyecto no se rechaza aquí (contiene lo sensible, no está dentro): el aislamiento tapa sus secretos.
    Enlaces simbólicos y mayúsculas/minúsculas se canonizan. No existe ningún parámetro para saltarse esta comprobación."""
    if case_insensitive is None:
        case_insensitive = sys.platform == "darwin" or os.name == "nt"
    try:
        real = os.path.realpath(str(root))
    except (OSError, ValueError):
        return "ruta de proyecto no resoluble"
    if homes is None:
        homes = [Path.home()]
    for h in homes:
        if is_sensitive(real, home=h, case_insensitive=case_insensitive) or is_sensitive(str(root), home=h, case_insensitive=case_insensitive):
            return "el proyecto está dentro de una carpeta de secretos o datos internos"
    if data_dir is None:
        try:
            from app.platform_support import paths as _p
            data_dir = _p.data_dir()
        except Exception:                                   # noqa: BLE001 — sin carpeta de datos resoluble solo rige lo de HOME
            data_dir = None
    if data_dir is not None:
        def norm(x: str) -> list[str]:
            ps = _partes(x)
            return [q.lower() for q in ps] if case_insensitive else ps
        pr = norm(real)
        for d in {str(data_dir), os.path.realpath(str(data_dir))}:
            pd = norm(d)
            if pr[:len(pd)] == pd:
                resto = pr[len(pd):]
                if len(resto) >= 3 and resto[0] == "projects" and resto[2] == "files":
                    continue
                if len(resto) >= 3 and resto[0] == "components":   # <datos>/components/<kind>/<slug>: raíz legítima de componentes
                    continue
                return "el proyecto es la carpeta de datos de Andromeda o está dentro de ella"
    return None


__all__ = ["refuse_project_root", "SENSITIVE_HOME", "SENSITIVE_HOME_WRITE", "TOP_LEVEL_NAMES", "SECRET_FILE_NAMES", "HOME_ONLY_NAMES", "text_pattern", "is_sensitive",
           "SECRET_NAME_PATTERNS", "is_secret_name"]
