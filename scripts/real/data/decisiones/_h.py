"""Ayudas de autoría de los bancos (f=fácil, m=media, d=difícil). E=ejemplo, A=ambiguo, O=fuera de ámbito (etiqueta «ninguna / no sé»)."""
NINGUNA = "ninguna / no sé"


def E(estado, etiqueta, dif="m"):
    return {"estado": estado, "etiqueta_correcta": etiqueta, "dificultad": dif, "ambiguo": False, "fuera_de_ambito": False}


def A(estado, etiqueta, dif="d"):
    return {"estado": estado, "etiqueta_correcta": etiqueta, "dificultad": dif, "ambiguo": True, "fuera_de_ambito": False}


def O(estado, dif="m"):
    return {"estado": estado, "etiqueta_correcta": NINGUNA, "dificultad": dif, "ambiguo": False, "fuera_de_ambito": True}
