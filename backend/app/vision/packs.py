"""packs.py — complementos de visión y qué hace la app sin ellos. Los pesos nunca van en la app: se descargan si la persona lo pide.

Dos de los modelos de la especificación no se pueden ofrecer con un botón y se dice por qué: el detector de OmniParser v2 (`icon_detect`) es
AGPL-3.0, que las reglas del proyecto excluyen, y los pesos de SAM 3.1 exigen aceptar la licencia de Meta con una cuenta. De
«docling / mineru» se admite Docling (MIT); MinerU tiene licencia propia y haría lo mismo."""
from __future__ import annotations

from app.environments.packs import File, Pack, status

# Revisión fija. La variante int16 acierta como float32 en las fotos de prueba con 38 MB en vez de 123. La q8, más pequeña, no carga con el
# onnxruntime 1.23.2 que lleva la app de macOS.
_RF = "https://huggingface.co/Younicorn/rf-detr-seg-nano-ONNX/resolve/ca884e906b9efdcad02547547202cdad3dd50af7/onnx/model_int16.onnx"
RFDETR = Pack("rf-detr", "vision", "RF-DETR Seg nano (COCO)", "Apache-2.0", "Reconocer personas y objetos en fotos (80 clases) y recortarlos por su silueta",
              lambda: (File("model.onnx", _RF, "0a2070acfdd1078fdae976bb44d03216e3083ae06e914d25b7eff94efceb6bc4", 38_460_157),), needs=("onnxruntime", "numpy"))
SAM3 = Pack("sam3", "vision", "SAM 3.1", "Licencia SAM de Meta (no libre)", "Recortar por texto con precisión de píxel",
            manual="Los pesos piden aceptar la licencia de Meta con una cuenta de Hugging Face: Andromeda no puede descargarlos por ti. Mientras tanto el recorte usa el fondo de la imagen o RF-DETR.")
OMNI = Pack("omniparser-v2", "vision", "OmniParser v2", "AGPL-3.0 (detector)", "Numerar los elementos de una captura",
            blocked="El detector de OmniParser v2 es AGPL-3.0, incompatible con las reglas de licencias del proyecto. Las cajas numeradas salen de la propia composición o del análisis de la imagen.")
DOCLING = Pack("docling", "vision", "Docling", "MIT", "Leer PDF complejos: tablas, columnas y fórmulas", needs=("docling",),
               manual="Instala «docling» en el Python de Andromeda (necesita PyTorch, varios GB). Si está, se usa; si no, los PDF se leen con pdfplumber o pypdf.")
ALL = (RFDETR, SAM3, OMNI, DOCLING)

FALLBACK = {"rf-detr": "análisis de regiones con Pillow", "sam3": "recorte por el color del fondo", "omniparser-v2": "cajas de la composición o regiones con Pillow",
            "docling": "pdfplumber / pypdf"}


def get(pid: str) -> Pack:
    p = next((p for p in ALL if p.id == pid), None)
    if p is None:
        raise ValueError(f"complemento desconocido «{str(pid)[:40]}»")
    return p


def catalog(root=None) -> list[dict]:
    out = []
    for p in ALL:
        s = status(p, root)
        if s["state"] == "manual" and p.needs and not s["missing"]:
            s["state"] = "ready"                          # Docling ya instalado en el Python de la app
        out.append({**s, "fallback": FALLBACK[p.id]})
    return out
