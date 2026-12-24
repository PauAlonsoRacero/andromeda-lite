# yaml-language-server: $schema=https://aka.ms/winget-manifest.singleton.1.6.0.schema.json
PackageIdentifier: PauAlonso.Andromeda
PackageVersion: {{VERSION}}
PackageLocale: es-ES
Publisher: Pablo Alonso
PackageName: Andromeda
License: MIT
ShortDescription: IA local (Ollama) con interfaz de escritorio, sin telemetría.
Installers:
  - Architecture: x64
    InstallerType: inno
    InstallerUrl: https://github.com/{{REPO}}/releases/download/v{{VERSION}}/Andromeda-Setup-{{VERSION}}.exe
    InstallerSha256: {{SHA256_WIN}}
ManifestType: singleton
ManifestVersion: 1.6.0
