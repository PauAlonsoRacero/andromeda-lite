"""Comparación de secretos en tiempo constante que no revienta con texto no ASCII (`hmac.compare_digest(str, str)` lanza TypeError)."""
from __future__ import annotations

import hmac


def eq(a: object, b: object) -> bool:
    """True si `a` y `b` son iguales; trata str/bytes y nunca lanza (R2-seguridad: un token no ASCII daba HTTP 500 en vez de 403)."""
    try:
        x = a.encode("utf-8", "surrogatepass") if isinstance(a, str) else bytes(a)    # type: ignore[arg-type]
        y = b.encode("utf-8", "surrogatepass") if isinstance(b, str) else bytes(b)    # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(x, y)
