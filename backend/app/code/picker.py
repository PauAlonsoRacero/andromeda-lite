"""picker.py — selector de carpeta nativo para el modo Code (1.4 §7).

En la app de escritorio lo normal es `window.pywebview.api.pick_folder()` (ventana nativa del propio pywebview). Esto es el respaldo del
servidor para el navegador o el CLI: abre el cuadro de diálogo del sistema en ESTE equipo (macOS: `osascript`; Linux: `zenity` o `kdialog`;
Windows: PowerShell). Solo devuelve la ruta elegida; registrarla (y validarla) lo hace después `POST /api/code/folders`.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

TIMEOUT_S = 300
PROMPT = "Elige la carpeta del proyecto"
_PS = ("Add-Type -AssemblyName System.Windows.Forms; $d = New-Object System.Windows.Forms.FolderBrowserDialog; "
       f"$d.Description = '{PROMPT}'; if ($d.ShowDialog() -eq 'OK') {{ Write-Output $d.SelectedPath }} else {{ exit 1 }}")


def command_for(platform: str | None = None, which=shutil.which) -> list[str] | None:
    """Orden del cuadro de diálogo del sistema, o None si no hay forma de abrirlo."""
    p = platform or sys.platform
    if p == "darwin":
        return ["/usr/bin/osascript", "-e", f'POSIX path of (choose folder with prompt "{PROMPT}")']
    if p.startswith("win"):
        return ["powershell", "-NoProfile", "-NonInteractive", "-STA", "-Command", _PS]
    if which("zenity"):
        return ["zenity", "--file-selection", "--directory", f"--title={PROMPT}"]
    if which("kdialog"):
        return ["kdialog", "--getexistingdirectory", os.path.expanduser("~")]
    return None


def parse_output(out: str) -> str | None:
    line = (out or "").strip().splitlines()
    path = line[-1].strip() if line else ""
    if not path:
        return None
    if len(path) > 1:
        path = path.rstrip("/\\") or path            # osascript devuelve «/Users/x/proyecto/»
    return path if os.path.isabs(path) or (len(path) > 2 and path[1] == ":") else None


def pick(platform: str | None = None, run=subprocess.run, which=shutil.which) -> dict:
    """{path, cancelled, error}. «Cancelar» no es un error."""
    cmd = command_for(platform, which)
    if cmd is None:
        return {"path": None, "cancelled": False, "error": "no hay un selector de carpetas en este sistema (instala zenity o kdialog): escribe la ruta"}
    try:
        r = run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"path": None, "cancelled": True, "error": ""}
    except OSError as exc:
        return {"path": None, "cancelled": False, "error": f"no se pudo abrir el selector: {exc}"}
    path = parse_output(r.stdout)
    if r.returncode == 0 and path:
        return {"path": path, "cancelled": False, "error": ""}
    err = (r.stderr or "").lower()
    if r.returncode == 1 or "cancel" in err:               # osascript -128 «User canceled», zenity/kdialog 1
        return {"path": None, "cancelled": True, "error": ""}
    return {"path": None, "cancelled": False, "error": ((r.stderr or "").strip().splitlines() or ["el selector falló"])[-1][:200]}
