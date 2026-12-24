cask "andromeda" do
  version "{{VERSION}}"
  sha256 "{{SHA256_MAC}}"

  url "https://github.com/{{REPO}}/releases/download/v#{version}/Andromeda-macos.zip"
  name "Andromeda"
  desc "IA local (Ollama) con interfaz de escritorio, sin telemetría"
  homepage "https://github.com/{{REPO}}"

  app "Andromeda.app"

  zap trash: "~/.andromeda"

  caveats <<~EOS
    La app no está firmada ni notarizada mientras no haya cuenta de Apple Developer:
    la primera vez, clic derecho > Abrir.
  EOS
end
