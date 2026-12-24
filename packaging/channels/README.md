# Canales de distribución (F86)

Plantillas de winget, Scoop y Homebrew. **No publican nada**: `scripts/gen_channel_manifests.py SHA256SUMS`
rellena versión y hashes con los de la release real y falla si falta alguno.

| Canal | Plantilla | Dónde se envía (manual) |
|---|---|---|
| winget | `Pablo.Andromeda.yaml.tpl` | PR a `microsoft/winget-pkgs` |
| Scoop | `andromeda.json.tpl` | bucket propio o `ScoopInstaller/Extras` |
| Homebrew | `andromeda.rb.tpl` | tap propio (`homebrew-andromeda`) |

Sin verificar: requisitos de revisión de cada repositorio, que winget acepte `InstallerType: inno` con este instalador,
y que SmartScreen/Gatekeeper no bloqueen mientras los binarios no estén firmados. Probar con `winget validate`,
`scoop install` desde el JSON y `brew audit --cask` en máquinas reales antes de enviar.
