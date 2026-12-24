{
  "version": "{{VERSION}}",
  "description": "Andromeda Lite: IA local (Ollama) con interfaz de escritorio. Sin telemetría.",
  "homepage": "https://github.com/{{REPO}}",
  "license": "MIT",
  "architecture": {
    "64bit": {
      "url": "https://github.com/{{REPO}}/releases/download/v{{VERSION}}/Andromeda-Setup-{{VERSION}}.exe",
      "hash": "{{SHA256_WIN}}"
    }
  },
  "innosetup": true,
  "checkver": { "github": "https://github.com/{{REPO}}" },
  "autoupdate": {
    "architecture": {
      "64bit": { "url": "https://github.com/{{REPO}}/releases/download/v$version/Andromeda-Setup-$version.exe" }
    }
  },
  "notes": "Instalador sin firmar mientras no haya certificado: SmartScreen puede avisar la primera vez."
}
