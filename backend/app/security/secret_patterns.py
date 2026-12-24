"""Formatos de clave que se tapan en registros, informes, memoria y chats compartidos. Lista única: se amplía solo aquí.

Cada regla es (tipo, patrón). El grupo `v`, si existe, es solo el valor: quien quiera conservar el nombre del campo sustituye ese grupo.
"""
from __future__ import annotations

import re

_PREFIJOS = "|".join((
    r"sk-[A-Za-z0-9_\-]{16,}", r"(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{10,}", r"whsec_[A-Za-z0-9+/=]{16,}",
    r"gh[pousr]_[A-Za-z0-9]{20,}", r"github_pat_\w{20,}", r"gl(?:pat|dt|rt|cbt|ptt|ft|soat|agent|oas)-[\w\-.]{16,}",
    r"(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b", r"xox[a-z]-[A-Za-z0-9-]{10,}", r"xapp-[A-Za-z0-9-]{10,}",
    r"AIza[0-9A-Za-z_\-]{30,}", r"ya29\.[\w\-]{20,}", r"GOCSPX-[\w\-]{16,}",
    r"hf_[A-Za-z0-9]{20,}", r"npm_[A-Za-z0-9]{30,}", r"pypi-[\w\-]{30,}", r"do[opr]_v1_[a-f0-9]{40,}",
    r"SG\.[\w\-]{16,}\.[\w\-]{16,}", r"(?:SK|AC)[0-9a-f]{32}\b", r"\d{8,10}:[A-Za-z0-9_\-]{35}\b",
    r"[MNO][A-Za-z\d_\-]{23,27}\.[\w\-]{6}\.[\w\-]{27,}", r"shp(?:at|ca|pa|ss)_[a-fA-F0-9]{32,}", r"sq0[a-z]{3}-[\w\-]{20,}",
    r"gsk_[A-Za-z0-9]{20,}", r"xai-[A-Za-z0-9]{20,}", r"pplx-[A-Za-z0-9]{20,}", r"r8_[A-Za-z0-9]{30,}", r"tvly-[\w\-]{16,}",
    r"figd_[\w\-]{20,}", r"lin_api_[A-Za-z0-9]{20,}", r"(?:ntn|secret)_[A-Za-z0-9]{40,}", r"vc[a-z]_[A-Za-z0-9]{20,}",
    r"AGE-SECRET-KEY-1[0-9A-Z]{20,}",
))
_VALOR = (r"(?P<v>(?:Bearer|Basic|Token|Digest)\s+[^\s\"']+|(?<=\")[^\"\n]{4,}?(?=\\*\")|(?<=')[^'\n]{4,}?(?=\\*')"
          r"|(?!(?:[A-Za-z_]\w*\.)+\w+[(\[])[^\s\"'`,;&]{6,})")          # `x = os.environ.get(…)` es código, no un valor
_SIGNO = r"\\*[\"']?\s*(?:=>|[:=])\s*\\*[\"']?"

RULES: list[tuple[str, re.Pattern]] = [
    ("clave_privada", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"
                                 r"(?:[\s\S]{0,20000}?-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----|(?:\s*(?:Proc-Type|DEK-Info|Version|Comment):[^\n]*)*(?:(?:\s|\\n)+[A-Za-z0-9+/=]{16,})*)")),
    ("clave_api", re.compile(rf"(?<![A-Za-z0-9])(?:{_PREFIJOS})")),
    ("clave_api", re.compile(r"https://hooks\.slack\.com/(?:services|workflows)/[\w/]+|https://(?:\w+\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w\-]+")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}(?:\.[A-Za-z0-9_\-]*)?")),
    ("credencial", re.compile(r"(?<=://)[^\s/:@\"']*:(?P<v>[^\s/@\"']+)(?=@)")),
    ("credencial", re.compile(r"(?i)[?&](?:sig|signature|key|x-amz-signature|x-amz-credential|x-amz-security-token|code|access_token)="
                              r"(?P<v>[^\s&#\"'<>]{12,})")),
    ("credencial", re.compile(
        r"(?i)(?:pass(?:word|wd|phrase)|pwd|contraseña|contrasenya|passwort|mot[ _]de[ _]passe|密码|secret|authorization|credential"
        r"|(?:api|access|private|account|encryption|signing|auth|master)[ _\-]?key|clave[ _](?:api|secreta|privada))"
        r"(?:[_\-](?:access[_\-]?)?(?:key|value|token|secret|base))?" + _SIGNO + _VALOR)),
    ("credencial", re.compile(r"(?i)(?:token|cookie|session[_\-]?id)" + _SIGNO + r"(?!\d{1,9}\b)" + _VALOR)),
    ("credencial", re.compile(r"(?i)(?<!\S)--?(?:password|passwd|token|api-?key|secret)\s+(?!-)(?P<v>[^\s\"']{6,})")),
    ("bearer", re.compile(r"(?i)\bBearer\s+(?P<v>[A-Za-z0-9._~+/\-]{16,}=*)")),
    ("bearer", re.compile(r"\bBasic\s+(?P<v>[A-Za-z0-9+/]{12,}={0,2})(?![A-Za-z0-9])")),
]


def hide(text: str, mark: str = "[oculto]") -> str:
    """El texto con cada clave cambiada por `mark`; se conserva el nombre del campo."""
    for _tipo, rx in RULES:
        con_valor = "v" in rx.groupindex

        def _cambia(m: re.Match, con_valor=con_valor) -> str:
            if not con_valor:
                return mark
            if m.group("v").startswith(mark):
                return m.group(0)
            a, b = m.span("v")
            return m.group(0)[:a - m.start()] + mark + m.group(0)[b - m.start():]
        text = rx.sub(_cambia, text)
    return text
