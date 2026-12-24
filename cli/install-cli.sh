#!/usr/bin/env bash
# ============================================================
#  ANDROMEDA CLI — Instalador para macOS / Linux
#  Copia el CLI a ~/.andromeda/bin y crea el comando `andromeda`.
#  El CLI NO se actualiza con la app: vuelve a ejecutar este script
#  tras actualizar Andromeda para tener la versión que le corresponde.
# ============================================================
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.andromeda/bin"
CLI_SRC="$SCRIPT_DIR/andromeda_cli.py"

GREEN='\033[0;32m'; CYAN='\033[0;36m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'

echo ""
echo -e "${CYAN}  ✦ Instalando Andromeda CLI...${NC}"
echo ""

# Python 3.9 o superior (el CLI solo usa la biblioteca estándar)
PYTHON_BIN=""
if command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3)"
fi
if [ -z "$PYTHON_BIN" ]; then
    echo -e "${RED}  [ERROR] Python 3 no encontrado.${NC}"
    echo "  Instala con: brew install python3  (macOS)"
    echo "               sudo apt install python3  (Ubuntu)"
    exit 1
fi
if ! "$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'; then
    echo -e "${RED}  [ERROR] Hace falta Python 3.9 o superior: $("$PYTHON_BIN" --version)${NC}"
    exit 1
fi
echo -e "${GREEN}  [OK] $("$PYTHON_BIN" --version) en $PYTHON_BIN${NC}"
echo "      El comando usará ese Python. Si lo desinstalas, vuelve a ejecutar este script."

mkdir -p "$BIN_DIR"
cp "$CLI_SRC" "$BIN_DIR/andromeda_cli.py"

# Wrapper: fija el Python con el que se instaló
cat > "$BIN_DIR/andromeda" << WRAPPER
#!/usr/bin/env bash
exec "$PYTHON_BIN" "\$HOME/.andromeda/bin/andromeda_cli.py" "\$@"
WRAPPER
chmod +x "$BIN_DIR/andromeda"

# PATH: bash y zsh (se crea el rc si falta: un Mac nuevo no trae ~/.zshrc) y fish
add_line() {  # archivo, línea
    mkdir -p "$(dirname "$1")"
    touch "$1"
    if ! grep -q "andromeda/bin" "$1" 2>/dev/null; then
        printf '\n# Andromeda CLI\n%s\n' "$2" >> "$1"
        echo -e "${GREEN}  [OK] PATH añadido a $1${NC}"
    fi
}
LINE_POSIX='export PATH="$HOME/.andromeda/bin:$PATH"'
case "$(basename "${SHELL:-}")" in
    zsh)  add_line "$HOME/.zshrc" "$LINE_POSIX" ;;
    bash) add_line "$HOME/.bashrc" "$LINE_POSIX"
          [ "$(uname)" = "Darwin" ] && add_line "$HOME/.bash_profile" "$LINE_POSIX" ;;
    fish) add_line "$HOME/.config/fish/config.fish" 'fish_add_path $HOME/.andromeda/bin' ;;
    *)    add_line "$HOME/.profile" "$LINE_POSIX" ;;
esac
# además, los rc de otros shells que ya existan
for RCFILE in "$HOME/.bashrc" "$HOME/.zshrc"; do
    if [ -f "$RCFILE" ]; then add_line "$RCFILE" "$LINE_POSIX"; fi
done

# Symlink en /usr/local/bin si hay permisos
if [ -w "/usr/local/bin" ]; then
    ln -sf "$BIN_DIR/andromeda" /usr/local/bin/andromeda
    echo -e "${GREEN}  [OK] Symlink creado en /usr/local/bin/andromeda${NC}"
fi

echo ""
echo -e "${GREEN}  ✦ Andromeda CLI instalado${NC}"
echo "    Uso:  andromeda \"explica este error\"   |   andromeda --shell   |   andromeda --help"
echo -e "${YELLOW}  Abre una terminal nueva para usar 'andromeda'.${NC}"
echo "  El CLI encuentra la app y su token en ~/.andromeda/session.json (la app debe estar abierta)."
echo ""
