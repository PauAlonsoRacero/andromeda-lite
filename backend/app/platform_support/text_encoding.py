"""text_encoding.py — leer y escribir texto conservando su codificación (decisión de Pau, 30-nov; DECISIONES-maestro-ver4.2).

Antes un archivo Latin-1 / Windows-1252 (habitual en proyectos antiguos de Windows) no se podía leer ni editar: «no es texto UTF-8».
Ahora la detección es CONSERVADORA y sin dependencias (nada de chardet):

  1. UTF-8 (con o sin BOM; el BOM se conserva en el texto, como hasta ahora — AUD-FILES-03).
  2. Si no es UTF-8 y no parece binario (bytes nulos, firma de formato binario, muchos caracteres de control) → Windows-1252.
  3. Latin-1 solo como último recurso, cuando hay bytes que cp1252 no define (0x81, 0x8D, 0x8F, 0x90, 0x9D).

Al escribir se usa LA MISMA codificación del archivo existente. Si el texto nuevo trae caracteres que no caben en ella, se lanza
`EncodingMismatch` con la lista de caracteres: nunca se sustituyen en silencio por «?». Quien llama puede convertir el archivo a
UTF-8 de forma explícita (`to_utf8=True`).
"""
from __future__ import annotations

import codecs

UTF8 = "utf-8"
CP1252 = "cp1252"
LATIN1 = "latin-1"
NOMBRES = {UTF8: "UTF-8", CP1252: "Windows-1252", LATIN1: "Latin-1 (ISO-8859-1)"}

_FIRMAS_BINARIAS = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"%PDF-", b"PK\x03\x04", b"\x7fELF", b"\xca\xfe\xba\xbe",
                    b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"SQLite format 3", b"\x1f\x8b", b"BZh", b"7z\xbc\xaf",
                    b"Rar!", b"\xd0\xcf\x11\xe0", b"OggS", b"RIFF", b"ID3", b"wOFF", b"wOF2")
_NO_CP1252 = (b"\x81", b"\x8d", b"\x8f", b"\x90", b"\x9d")      # bytes sin carácter en cp1252: solo latin-1 los lee
# Controles que SÍ aparecen en texto: tab, LF, CR, FF, VT, ESC (secuencias ANSI en logs), BS.
_CONTROLES_TEXTO = frozenset(b"\t\n\r\x0c\x0b\x1b\x08")


class EncodingMismatch(ValueError):
    """El texto nuevo tiene caracteres que no caben en la codificación del archivo."""

    def __init__(self, encoding: str, chars: list[str]):
        self.encoding, self.chars = encoding, chars
        muestra = ", ".join(f"«{c}» (U+{ord(c):04X})" for c in chars[:10]) + (f" y {len(chars) - 10} más" if len(chars) > 10 else "")
        super().__init__(f"el archivo está en {NOMBRES.get(encoding, encoding)} y el texto nuevo tiene caracteres que no caben en "
                         f"esa codificación: {muestra}. Quítalos o convierte el archivo a UTF-8 (to_utf8=true); "
                         "no se sustituyen en silencio por «?»")


def looks_binary(data: bytes) -> bool:
    """¿Parece binario? Bytes nulos, firma de formato binario o > 2 % de caracteres de control que no se usan en texto."""
    if not data:
        return False
    if b"\x00" in data or data.startswith(_FIRMAS_BINARIAS):
        return True
    muestra = data[:65536]
    raros = sum(1 for b in muestra if b < 0x20 and b not in _CONTROLES_TEXTO) + muestra.count(0x7f)
    return raros > max(2, len(muestra) // 50)


def decode(data: bytes, *, partial: bool = False) -> tuple[str, str] | None:
    """(texto, codificación) o None si no es texto. UTF-8 primero; si falla y no parece binario, cp1252; si cp1252 no define
    algún byte, latin-1. El BOM UTF-8 se queda en el texto (al reescribir vuelve a salir tal cual). `partial`: `data` es solo el
    principio del archivo (un carácter UTF-8 cortado al final no lo convierte en cp1252)."""
    try:
        txt = codecs.getincrementaldecoder(UTF8)().decode(data, final=not partial)
    except UnicodeDecodeError:
        pass
    else:
        return (txt, UTF8) if "\x00" not in txt else None
    if looks_binary(data):
        return None
    try:
        return data.decode(CP1252), CP1252
    except UnicodeDecodeError:
        return data.decode(LATIN1), LATIN1


def detect(data: bytes) -> str | None:
    r = decode(data)
    return r[1] if r else None


def detect_stream(f, chunk: int = 1 << 20) -> str:
    """Codificación de un archivo abierto en binario (con seek), por trozos: no lo carga entero. Binario → 'utf-8'."""
    dec = codecs.getincrementaldecoder(UTF8)()
    primero = True
    while True:
        b = f.read(chunk)
        if primero and looks_binary(b):
            return UTF8
        primero = False
        try:
            dec.decode(b, final=not b)
        except UnicodeDecodeError:
            break
        if not b:
            return UTF8
    f.seek(0)                                     # no es UTF-8: ¿algún byte que cp1252 no define? → latin-1
    while b := f.read(chunk):
        if any(x in b for x in _NO_CP1252):
            return LATIN1
    return CP1252


def encode(text: str, encoding: str = UTF8) -> bytes:
    """Codifica en `encoding`. Lanza EncodingMismatch (con los caracteres concretos) si alguno no cabe; nunca «?» silencioso."""
    if encoding == UTF8:
        return text.encode(UTF8)
    try:
        return text.encode(encoding)
    except UnicodeEncodeError:
        malos: list[str] = []
        for ch in dict.fromkeys(text):
            try:
                ch.encode(encoding)
            except UnicodeEncodeError:
                malos.append(ch)
        raise EncodingMismatch(encoding, malos) from None


def decode_lossy(data: bytes, *, partial: bool = False) -> str:
    """Para vistas previas y diffs: la codificación detectada si es texto; si no, UTF-8 con sustitución (como antes)."""
    r = decode(data, partial=partial)
    return r[0] if r else data.decode(UTF8, "replace")
