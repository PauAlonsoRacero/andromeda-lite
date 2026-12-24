"""Trocear una línea de comandos en argumentos. En Windows `\\` separa carpetas y no es un escape, salvo delante de una comilla."""
from __future__ import annotations

import os
import shlex

_Q = "\ue000"          # comilla escapada (`\\"`) mientras se trocea


def split(text: str, *, punct: str = "", windows: bool | None = None) -> list[str]:
    """Como `shlex.split`. `punct`: signos que forman su propio trozo (`;&|`). ValueError si queda una comilla sin cerrar."""
    win = os.name == "nt" if windows is None else windows
    lex = shlex.shlex(text.replace('\\"', _Q) if win else text, posix=True, punctuation_chars=punct or False)
    lex.whitespace_split = True
    if win:
        lex.escape = ""
    if not punct:
        lex.commenters = ""
    toks = list(lex)
    return [t.replace(_Q, '"') for t in toks] if win else toks
