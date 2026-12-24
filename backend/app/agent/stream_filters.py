"""stream_filters.py — qué parte de lo que el modelo escribe es TEXTO PARA LA PERSONA, para mostrarlo según llega.

  · native      : todo el contenido es texto (las llamadas a herramientas llegan aparte).
  · structured  : el modelo escribe un JSON {"message": "...", "tool_calls": [...]}; solo se muestra el valor de «message».
  · text        : el texto acaba en cuanto empieza un bloque ```andromeda:… (acción sobre archivos).
Son puros y se prueban sin modelo. Lo que se muestra en vivo es solo una vista previa: la respuesta final sigue saliendo del análisis
completo de la ronda (`parse_structured` / `parse_text`)."""
from __future__ import annotations


class JsonMessageExtractor:
    """Extrae de forma incremental el valor de la clave `message` de un JSON que llega por trozos."""

    _ESC = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "/": "/", "\\": "\\", '"': '"'}

    def __init__(self, key: str = "message") -> None:
        self.key = f'"{key}"'
        self.buf = ""
        self.pos = -1           # índice del primer carácter del valor (tras la comilla de apertura); -1 = aún no se ha visto
        self.done = False
        self._i = 0             # cuánto del valor se ha procesado
        self._pending_esc = ""  # escape incompleto al final del trozo anterior

    def feed(self, piece: str) -> str:
        if self.done or not piece:
            return ""
        self.buf += piece
        if self.pos < 0:
            k = self.buf.find(self.key)
            if k < 0:
                return ""
            j = k + len(self.key)
            while j < len(self.buf) and self.buf[j] in " \t\r\n":
                j += 1
            if j >= len(self.buf) or self.buf[j] != ":":
                return ""
            j += 1
            while j < len(self.buf) and self.buf[j] in " \t\r\n":
                j += 1
            if j >= len(self.buf) or self.buf[j] != '"':
                return ""
            self.pos = j + 1
            self._i = self.pos
        out: list[str] = []
        s, i = self.buf, self._i
        while i < len(s):
            c = s[i]
            if c == '"':
                self.done = True
                i += 1
                break
            if c == "\\":
                if i + 1 >= len(s):
                    break                      # escape cortado: se completa con el siguiente trozo
                n = s[i + 1]
                if n == "u":
                    if i + 6 > len(s):
                        break
                    try:
                        out.append(chr(int(s[i + 2:i + 6], 16)))
                    except ValueError:
                        out.append("?")
                    i += 6
                    continue
                out.append(self._ESC.get(n, n))
                i += 2
                continue
            out.append(c)
            i += 1
        self._i = i
        return "".join(out)


_MARK = "```andromeda:"


def cut_text_actions(text: str) -> str:
    """Texto visible de una respuesta en modo `text`: se corta donde empieza el primer bloque de acción (o una posible apertura parcial)."""
    k = text.find(_MARK)
    if k >= 0:
        return text[:k].rstrip("\n")
    for n in range(len(_MARK) - 1, 0, -1):           # «```andro» a medio escribir: aún no se muestra
        if text.endswith(_MARK[:n]):
            return text[:-n]
    return text
