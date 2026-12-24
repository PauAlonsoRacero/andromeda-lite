// outputActions.js — 16-dic: «Abrir» y «Descargar» del archivo que creó el agente SIN que la ventana de la app navegue al archivo.
// Pau: «al descargar el archivo me lo ha abierto y no tengo manera de tirar para atrás». La ventana de escritorio no tiene barra ni
// botón Atrás: un <a href> al archivo la convertía en el visor del archivo. Ahora, en escritorio:
//   · Descargar → el backend lo copia a Descargas (POST /api/files/export) y se avisa dónde quedó.
//   · Abrir     → con la app del sistema (POST /api/files/open-in); los tipos con contenido activo (html, svg…) se muestran en Finder /
//                 Explorador, porque abrirlos con el sistema los ejecutaría (lista de files.py).
// En el navegador (modo web) siguen los enlaces normales, que abren pestaña nueva o descargan.
// Funciones puras con dependencias inyectadas (probadas con node --test).

import { placeQuery } from './fileCard.js'

export const ACTIVE_EXT = new Set(['html', 'htm', 'svg', 'js', 'py', 'sh', 'bat', 'cmd', 'ps1', 'docm', 'xlsm', 'pptm'])
const extOf = (p) => (String(p || '').split('/').pop().split('.').pop() || '').toLowerCase()
const q = encodeURIComponent

export function rawUrl(o, download = false) {
  return `/api/files/raw?path=${q(o.path)}${placeQuery(o)}${download ? '&download=1' : ''}`
}

/** Qué hacer al pulsar «Abrir»: {how:'system'|'reveal'|'tab', app?} */
export function openPlan(o, desktop) {
  if (!desktop) return { how: 'tab', url: rawUrl(o) }
  if (o.project && !o.folder) return { how: 'download' }                // fuera de la carpeta de trabajo: se deja en Descargas, nunca se navega
  return ACTIVE_EXT.has(extOf(o.path)) ? { how: 'reveal', app: 'reveal' } : { how: 'system', app: 'default' }
}

/** Abre sin navegar la ventana. Devuelve {ok, key, detail?} con la clave del aviso que mostrar. */
export async function openOutput(o, { desktop, post, openTab, download }) {
  const plan = openPlan(o, desktop)
  if (plan.how === 'tab') { openTab(plan.url); return { ok: true, key: '' } }
  if (plan.how === 'download') return downloadOutput(o, { desktop, download })
  const where = { path: o.path, ...(o.folder ? { folder: o.folder } : {}) }
  const r = await post('/api/files/open-in', { ...where, app: plan.app }).catch(() => null)
  if (r && r.opened) return { ok: true, key: plan.how === 'reveal' ? 'out.revealed' : 'out.opened' }
  if (plan.app === 'default') {                            // el sistema no pudo: al menos se enseña dónde está
    const r2 = await post('/api/files/open-in', { ...where, app: 'reveal' }).catch(() => null)
    if (r2 && r2.opened) return { ok: true, key: 'out.revealed' }
  }
  return { ok: false, key: 'out.open_failed' }
}

/** Descarga sin navegar: en escritorio copia a Descargas; en el navegador, descarga normal. */
export async function downloadOutput(o, { desktop, download }) {
  const r = await download(o.path, o.project || null, o.folder || '')
  if (!r?.ok) return { ok: false, key: 'out.download_failed', detail: r?.error || '' }
  return desktop ? { ok: true, key: 'out.saved', detail: r.name || r.saved || '' } : { ok: true, key: '' }
}
