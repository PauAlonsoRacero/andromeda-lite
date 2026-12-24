"""desktop/back_bar.py — 16-dic: botón «Volver a Andromeda» para la ventana de escritorio (sin barra ni botón Atrás).

Lo inyecta desktop.py en cada carga de página; en la interfaz de la app no hace nada."""
from __future__ import annotations

import json


def script_barra_volver() -> str:
    """16-dic: red de seguridad de la ventana sin barra de navegación. Si algo la lleva a un archivo (/api/…: un enlace de descarga,
    «Abrir», una vista previa), se añade un botón fijo «← Volver a Andromeda» (y Esc / Cmd+[ / Alt+←) para regresar. En la app
    nunca hace nada: solo actúa fuera de la interfaz."""
    textos = {"es": "← Volver a Andromeda", "ca": "← Tornar a Andromeda", "en": "← Back to Andromeda", "de": "← Zurück zu Andromeda",
              "fr": "← Retour à Andromeda", "zh": "← 返回 Andromeda"}
    return ("(() => {"
            "  try {"
            "    const p = location.pathname || '/';"
            "    if (!(p.startsWith('/api/') || p.startsWith('/files/') || p.startsWith('/preview/'))) return;"
            "    if (document.getElementById('andromeda-volver')) return;"
            f"    const T = {json.dumps(textos, ensure_ascii=False)};"
            "    const l = (navigator.language || 'es').slice(0, 2);"
            "    const volver = () => { if (history.length > 1) history.back(); else location.replace('/'); };"
            "    const b = document.createElement('button');"
            "    b.id = 'andromeda-volver'; b.type = 'button'; b.textContent = T[l] || T.es;"
            "    b.setAttribute('style', 'position:fixed;top:12px;left:12px;z-index:2147483647;padding:8px 14px;border-radius:10px;'"
            "      + 'border:1px solid rgba(255,255,255,.18);background:rgba(16,16,24,.88);color:#fff;font:600 13px system-ui,sans-serif;'"
            "      + 'cursor:pointer;box-shadow:0 6px 24px rgba(0,0,0,.35)');"
            "    b.addEventListener('click', volver);"
            "    (document.body || document.documentElement).appendChild(b);"
            "    addEventListener('keydown', (e) => { if (e.key === 'Escape' || ((e.metaKey || e.ctrlKey) && e.key === '[') || (e.altKey && e.key === 'ArrowLeft')) volver(); });"
            "  } catch (e) {}"
            "})()")
