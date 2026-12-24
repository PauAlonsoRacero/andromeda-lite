"""mac_keychain.py — Mira el llavero de macOS sin abrir ventanas.

Guardar una clave de prueba sin llavero predeterminado hace que macOS muestre «Keychain Not Found» en cada intento. Antes de
escribir se pregunta por su estado (no abre nada) y la prueba se hace con la interacción del sistema desactivada."""
from __future__ import annotations

import contextlib
import ctypes
import sys

_UNLOCKED = 1            # kSecUnlockStateStatus


def _security():
    if sys.platform != "darwin":
        return None
    try:
        lib = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
        lib.SecKeychainCopyDefault.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        lib.SecKeychainGetStatus.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        lib.SecKeychainGetUserInteractionAllowed.argtypes = [ctypes.POINTER(ctypes.c_ubyte)]
        lib.SecKeychainSetUserInteractionAllowed.argtypes = [ctypes.c_ubyte]
        return lib
    except (OSError, AttributeError):
        return None


def state() -> str:
    """'ready' · 'locked' · 'missing' · 'unknown' (no es macOS o no se pudo preguntar)."""
    lib = _security()
    if lib is None:
        return "unknown"
    with no_prompts():
        ref, st = ctypes.c_void_p(), ctypes.c_uint32()
        if lib.SecKeychainCopyDefault(ctypes.byref(ref)) != 0 or not ref.value:
            return "missing"
        if lib.SecKeychainGetStatus(ref, ctypes.byref(st)) != 0:
            return "missing"                                   # hay ruta predeterminada, pero el llavero no existe
        return "ready" if st.value & _UNLOCKED else "locked"


@contextlib.contextmanager
def no_prompts():
    """Dentro de este bloque el llavero falla con un código en vez de abrir una ventana. Restaura el valor anterior."""
    lib = _security()
    if lib is None:
        yield
        return
    before = ctypes.c_ubyte(1)
    lib.SecKeychainGetUserInteractionAllowed(ctypes.byref(before))
    lib.SecKeychainSetUserInteractionAllowed(0)
    try:
        yield
    finally:
        lib.SecKeychainSetUserInteractionAllowed(before.value)
