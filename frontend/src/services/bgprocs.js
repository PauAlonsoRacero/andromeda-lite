/**
 * bgprocs.js — HAR-A03 en la interfaz: lógica pura de los procesos en segundo plano de Code (`/api/code/background*`).
 * Sin DOM: orden, estado legible, cuándo volver a preguntar y recorte de la salida para la vista.
 */
export const POLL_MS = 1500          // con algún proceso vivo
export const IDLE_MS = 8000          // sin procesos vivos (alguien puede lanzar uno desde el chat)
export const VIEW_CHARS = 8000       // lo que se pide y se pinta de la salida

/** Vivos primero; dentro, los más recientes arriba. */
export function ordenar(list) {
  return [...(list || [])].sort((a, b) => (Number(!!b.alive) - Number(!!a.alive)) || (Number(b.started || 0) - Number(a.started || 0)))
}

/** Estado para la etiqueta: 'running' | 'exited' (código 0) | 'failed' (otro código). */
export function estado(p) {
  if (p?.alive) return 'running'
  return p?.exit_code === 0 ? 'exited' : 'failed'
}

/** Intervalo hasta la siguiente consulta según haya algo vivo. */
export const siguiente = (list) => ((list || []).some(p => p.alive) ? POLL_MS : IDLE_MS)

/** URL de la lista filtrada por carpeta de Code (sin carpeta: todos). */
export const listUrl = (folderId) => `/api/code/background${folderId ? `?folder=${encodeURIComponent(folderId)}` : ''}`
export const tailUrl = (id) => `/api/code/background/${encodeURIComponent(id)}?chars=${VIEW_CHARS}`

/** Duración «1 min 05 s» desde `started` (segundos epoch) hasta ahora (ms). */
export function duracion(started, nowMs = Date.now()) {
  const s = Math.max(0, Math.round(nowMs / 1000 - Number(started || 0)))
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')} s`
}

/** Quita secuencias ANSI de color/cursor para mostrar la salida como texto plano. */
export const sinAnsi = (txt) => String(txt || '').replace(/\x1b\[[0-9;?]*[A-Za-z]/g, '').replace(/\r(?!\n)/g, '\n')
