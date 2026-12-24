#!/usr/bin/env bash
# install-linux.sh — dependencias del sistema que Andromeda usa en Linux (hoy: bubblewrap) y comprobación final.
#
# bubblewrap es lo que aísla run_command: escribe solo en la carpeta del proyecto, no ve tu carpeta personal y no tiene red.
# Sin él Andromeda funciona igual, pero los comandos (apagados por defecto) corren con tus permisos.
#
# Uso:  bash packaging/install-linux.sh [--dry-run] [--no-doctor]
#   --dry-run    solo enseña lo que ejecutaría
#   --no-doctor  no ejecuta `andromeda doctor` al final
# ANDROMEDA_PKG_MANAGER=apt|dnf|pacman|zypper|apk fuerza el gestor (para pruebas).
set -eu

DRY=0; DOCTOR=1
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    --no-doctor) DOCTOR=0 ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "opción desconocida: $a" >&2; exit 2 ;;
  esac
done

pm="${ANDROMEDA_PKG_MANAGER:-}"
if [ -z "$pm" ]; then
  for c in apt-get dnf pacman zypper apk; do command -v "$c" >/dev/null 2>&1 && { pm="$c"; break; }; done
fi
[ "$pm" = "apt" ] && pm="apt-get"

case "$pm" in
  apt-get) cmd="apt-get install -y bubblewrap" ;;
  dnf)     cmd="dnf install -y bubblewrap" ;;
  pacman)  cmd="pacman -S --noconfirm bubblewrap" ;;
  zypper)  cmd="zypper --non-interactive install bubblewrap" ;;
  apk)     cmd="apk add bubblewrap" ;;
  *) echo "No reconozco tu gestor de paquetes. Instala «bubblewrap» a mano y ejecuta: andromeda doctor" >&2; exit 1 ;;
esac

if command -v bwrap >/dev/null 2>&1; then
  echo "✓ bubblewrap ya está instalado: $(command -v bwrap)"
else
  if [ "$(id -u)" -ne 0 ]; then cmd="sudo $cmd"; fi
  echo "▸ $cmd"
  if [ "$DRY" -eq 0 ]; then
    # shellcheck disable=SC2086
    $cmd
  fi
fi

if [ "$DRY" -eq 1 ]; then echo "(dry-run: no se ha cambiado nada)"; exit 0; fi

# Algunas distribuciones (p. ej. Ubuntu 24.04) limitan los «user namespaces» sin privilegios y bubblewrap no arranca.
if command -v bwrap >/dev/null 2>&1 && ! bwrap --unshare-all --ro-bind /usr /usr --dev /dev -- /usr/bin/true >/dev/null 2>&1; then
  echo "⚠ bubblewrap está instalado pero no puede crear el aislamiento (¿user namespaces restringidos?)."
  echo "  Mira: sysctl kernel.apparmor_restrict_unprivileged_userns  (1 = restringido). Andromeda usará solo el bloqueo de red."
fi

if [ "$DOCTOR" -eq 1 ] && command -v andromeda >/dev/null 2>&1; then
  echo "▸ andromeda doctor"
  if ! andromeda doctor; then
    echo "⚠ andromeda doctor ha informado de algún problema (el instalador de dependencias terminó bien); revisa la salida de arriba."
  fi
else
  echo "Cuando Andromeda esté en marcha, ejecuta «andromeda doctor»: la línea «Aislamiento de comandos» debe decir «Aislado con bubblewrap»."
fi
