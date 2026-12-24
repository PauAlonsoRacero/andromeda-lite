"""core/backup_crypto.py — Cifrado opcional de las copias de seguridad con contraseña (CORE-09).

Diseño (documentado en docs/dev/adr-core09-copias-cifradas.md ANTES de implementarlo). No es criptografía propia: se
usan primitivas revisadas de la biblioteca `cryptography` y una construcción publicada.
- KDF: **scrypt** (n=2^15, r=8, p=1, 32 bytes). Sal aleatoria de 16 bytes por copia.
- AEAD: **AES-256-GCM** en modo **STREAM** (Hoang, Reyhanitabar, Rogaway y Vizár, CRYPTO 2015; el mismo esquema que
  usan age y Tink para archivos grandes). Trozos de 1 MiB; nonce de 12 bytes = prefijo aleatorio de 7 bytes + contador
  de 4 bytes (big-endian) + 1 byte que vale 1 solo en el ÚLTIMO trozo. Así se detecta cualquier trozo cambiado,
  reordenado, quitado o añadido, y también un archivo cortado.
- La cabecera (formato, parámetros, sal y prefijo) va como datos asociados de CADA trozo: tocarla invalida la copia.
- Sin dependencia nueva: `cryptography` ya se empaqueta en el escritorio (licencias de la nube). Si falta, cifrar o
  descifrar falla con un error claro; las copias sin cifrar siguen funcionando.

Formato: MAGIC (16 bytes) · longitud de la cabecera (4 bytes BE) · cabecera JSON · trozos [longitud (4 bytes BE) · texto cifrado].
"""
from __future__ import annotations

import base64
import binascii
import contextlib
import json
import os
import struct
import tempfile
from pathlib import Path

MAGIC = b"ANDROMEDA-ENC\x00\x01\n"          # 16 bytes
CHUNK = 1024 * 1024
_SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}
MIN_PASSWORD = 8
# N3-019/N3-020: presupuestos que se comprueban ANTES de derivar la clave o de leer trozos (la cabecera no es de fiar).
MIN_CHUNK, MAX_CHUNK = 4096, 16 * 1024 * 1024
MAX_CHUNKS = 1 << 20                        # nº de trozos por copia
MAX_TOTAL_CT = 3 * 1024**3                  # texto cifrado total (el .zip admite 2 GiB descomprimidos, ver backup.MAX_TOTAL)
KDF_MAX_MEM = 1 << 28                       # 128*n*r <= 256 MiB
KDF_MAX_COST = 1 << 23                      # n*r*p (el formato actual vale 2^18)


class BackupCryptoError(Exception):
    pass


class WrongPassword(BackupCryptoError):
    pass


def available() -> bool:
    try:
        import cryptography.hazmat.primitives.ciphers.aead  # noqa: F401
        return True
    except ImportError:
        return False


def is_encrypted(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def _check_kdf(n: int, r: int, p: int) -> None:
    if n < 2 ** 10 or n > 2 ** 20 or n & (n - 1):
        raise BackupCryptoError("Parámetros de cifrado fuera de rango.")
    if not (1 <= r <= 32 and 1 <= p <= 16) or 128 * n * r > KDF_MAX_MEM or n * r * p > KDF_MAX_COST:
        raise BackupCryptoError("Parámetros de cifrado fuera de rango.")


def _key(password: str, salt: bytes, params: dict) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=salt, length=32, n=int(params["n"]), r=int(params["r"]), p=int(params["p"])).derive(password.encode("utf-8"))


def _nonce(prefix: bytes, i: int, last: bool) -> bytes:
    return prefix + struct.pack(">I", i) + (b"\x01" if last else b"\x00")


class _StreamEncryptor:
    """Escritor con `write()` que cifra por trozos hacia un temporal ÚNICO 0600 (mkstemp) y lo renombra a `dst` en
    `finish()`. Mismo formato que antes. N3-016: permite cifrar el .zip mientras se genera, sin plaintext en disco."""

    def __init__(self, dst: Path, password: str, chunk: int = CHUNK):
        if not available():
            raise BackupCryptoError("Falta la biblioteca de cifrado (cryptography): no se pueden crear copias cifradas.")
        if len(password or "") < MIN_PASSWORD:
            raise BackupCryptoError(f"La contraseña debe tener al menos {MIN_PASSWORD} caracteres.")
        if not MIN_CHUNK <= int(chunk) <= MAX_CHUNK:
            raise BackupCryptoError("Tamaño de trozo no válido.")
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self.dst, self.chunk = Path(dst), int(chunk)
        self.prefix, salt = os.urandom(7), os.urandom(16)
        self.header = json.dumps({"v": 1, "kdf": "scrypt", **_SCRYPT, "salt": base64.b64encode(salt).decode(),
                                  "aead": "AES-256-GCM-STREAM", "chunk": self.chunk,
                                  "nonce_prefix": base64.b64encode(self.prefix).decode()}, separators=(",", ":")).encode()
        self.aes = AESGCM(_key(password, salt, _SCRYPT))
        fd, tmp = tempfile.mkstemp(prefix=f".{self.dst.name}.", suffix=".tmp", dir=str(self.dst.parent))   # 0600, único
        self.tmp, self.out = Path(tmp), os.fdopen(fd, "wb")
        self.buf, self.i = bytearray(), 0
        try:
            self.out.write(MAGIC + struct.pack(">I", len(self.header)) + self.header)
        except BaseException:
            self.abort()
            raise

    def _emit(self, data: bytes, last: bool) -> None:
        ct = self.aes.encrypt(_nonce(self.prefix, self.i, last), data, self.header)
        self.out.write(struct.pack(">I", len(ct)) + ct)
        self.i += 1

    def write(self, data) -> int:
        n = len(data)
        self.buf += data
        while len(self.buf) > self.chunk:                  # se retiene >=1 byte: el último trozo lleva la marca final
            self._emit(bytes(self.buf[:self.chunk]), False)
            del self.buf[:self.chunk]
        return n

    def flush(self) -> None:
        pass

    def finish(self) -> None:
        try:
            self._emit(bytes(self.buf), True)
            self.out.flush()
            os.fsync(self.out.fileno())
            self.out.close()
            os.replace(self.tmp, self.dst)
        except BaseException:
            self.abort()
            raise

    def abort(self) -> None:
        with contextlib.suppress(Exception):
            self.out.close()
        with contextlib.suppress(OSError):
            os.unlink(self.tmp)


@contextlib.contextmanager
def encrypt_stream(dst: Path, password: str, *, chunk: int = CHUNK):
    """Context manager: `with encrypt_stream(dst, pw) as sink: sink.write(...)`. Al salir sin error se publica `dst`;
    con error se borra solo el temporal propio."""
    enc = _StreamEncryptor(dst, password, chunk)
    try:
        yield enc
    except BaseException:
        enc.abort()
        raise
    enc.finish()


def encrypt_file(src: Path, dst: Path, password: str, *, chunk: int = CHUNK) -> None:
    """Cifra `src` en `dst` por trozos (memoria constante). `dst` se escribe en un temporal 0600 único y se renombra."""
    with encrypt_stream(dst, password, chunk=chunk) as sink, open(src, "rb") as inp:
        for bloque in iter(lambda: inp.read(chunk), b""):
            sink.write(bloque)


def _read_exact(fh, n: int, what: str) -> bytes:
    b = fh.read(n)
    if len(b) != n:
        raise BackupCryptoError(f"La copia cifrada está incompleta ({what}).")
    return b


def _int_field(h: dict, key: str, lo: int, hi: int) -> int:
    v = h.get(key)
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise BackupCryptoError("Parámetros de cifrado fuera de rango.")
    return v


def _b64_field(h: dict, key: str, length: int) -> bytes:
    try:
        b = base64.b64decode(h.get(key) or "", validate=True)
    except (binascii.Error, ValueError, TypeError):
        raise BackupCryptoError("Cabecera de cifrado dañada.") from None
    if len(b) != length:
        raise BackupCryptoError("Cabecera de cifrado dañada.")
    return b


def _parse_header(inp) -> tuple[bytes, dict, bytes, bytes, int]:
    if _read_exact(inp, len(MAGIC), "marca") != MAGIC:
        raise BackupCryptoError("No es una copia cifrada de Andromeda.")
    (hl,) = struct.unpack(">I", _read_exact(inp, 4, "cabecera"))
    if not 0 < hl < 4096:
        raise BackupCryptoError("Cabecera de cifrado dañada.")
    header = _read_exact(inp, hl, "cabecera")
    try:
        h = json.loads(header)
    except ValueError:
        raise BackupCryptoError("Cabecera de cifrado dañada.") from None
    if not isinstance(h, dict):
        raise BackupCryptoError("Cabecera de cifrado dañada.")
    if h.get("v") != 1 or h.get("aead") != "AES-256-GCM-STREAM" or h.get("kdf") != "scrypt":
        raise BackupCryptoError("Formato de cifrado desconocido (¿copia de una versión más nueva?).")
    n, r, p = _int_field(h, "n", 1, 2 ** 40), _int_field(h, "r", 1, 2 ** 20), _int_field(h, "p", 1, 2 ** 20)
    _check_kdf(n, r, p)                                       # ANTES de derivar la clave
    chunk = _int_field(h, "chunk", MIN_CHUNK, MAX_CHUNK)
    return header, h, _b64_field(h, "salt", 16), _b64_field(h, "nonce_prefix", 7), chunk


def decrypt_file(src: Path, dst: Path, password: str) -> None:
    """Descifra y AUTENTICA `src` en `dst`. Con contraseña errónea o copia alterada lanza WrongPassword /
    BackupCryptoError y no deja `dst` (el temporal propio se borra). Todo error de formato es BackupCryptoError."""
    if not available():
        raise BackupCryptoError("Falta la biblioteca de cifrado (cryptography): no se puede abrir una copia cifrada.")
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    dst = Path(dst)
    tmp: Path | None = None
    try:
        try:
            inp = open(src, "rb")
        except OSError as exc:
            raise BackupCryptoError(f"No se puede leer la copia: {type(exc).__name__}") from None
        with inp:
            header, h, salt, prefix, chunk = _parse_header(inp)
            aes = AESGCM(_key(password or "", salt, h))
            maxct = chunk + 16
            fd, name = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".tmp", dir=str(dst.parent))
            tmp = Path(name)
            with os.fdopen(fd, "wb") as out:
                i, visto_ultimo, total = 0, False, 0
                while True:
                    lb = inp.read(4)
                    if not lb:
                        break
                    if len(lb) != 4:
                        raise BackupCryptoError("La copia cifrada está incompleta (cortada).")
                    if visto_ultimo:
                        raise BackupCryptoError("La copia tiene datos de más después del final: está alterada.")
                    (n,) = struct.unpack(">I", lb)
                    if n < 16 or n > maxct:
                        raise BackupCryptoError("Trozo cifrado fuera de límites: copia dañada.")
                    total += n + 4
                    if i >= MAX_CHUNKS or total > MAX_TOTAL_CT:
                        raise BackupCryptoError("La copia cifrada supera los límites permitidos.")
                    ct = _read_exact(inp, n, "trozo")
                    nxt = inp.peek(1)[:1] if hasattr(inp, "peek") else b""
                    last = not nxt
                    try:
                        out.write(aes.decrypt(_nonce(prefix, i, last), ct, header))
                    except InvalidTag:
                        if i == 0:
                            raise WrongPassword("Contraseña incorrecta (o copia dañada).") from None
                        raise BackupCryptoError("La copia cifrada está dañada o fue modificada.") from None
                    visto_ultimo = last
                    i += 1
                if not visto_ultimo:
                    raise BackupCryptoError("La copia cifrada está incompleta (cortada).")
                out.flush()
                os.fsync(out.fileno())
        os.replace(tmp, dst)
        tmp = None
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
