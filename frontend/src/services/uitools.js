/** uitools.js — UI-07: qué iconos, chips y atajos se muestran (puro y probado). Un icono solo aparece si la función existe. */
import { labelKey, descKey } from './permmode.js'
export const TOOL_ICONS = { terminal: 'M4 17l6-6-6-6M12 19h8', browser: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c2.5 2.5 3.8 5.5 3.8 9s-1.3 6.5-3.8 9c-2.5-2.5-3.8-5.5-3.8-9S9.5 5.5 12 3z', files: 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z', run: 'M7 4.5v15l12-7.5z' }

/** Barra de iconos contextual: por modo (chat no lleva herramientas de código) y solo con las funciones disponibles. */
export function toolbarIcons(mode, available) {
  if (mode !== 'code') return []
  return (available || []).filter(x => TOOL_ICONS[x.id]).map(x => ({ id: x.id, title: x.title, d: TOOL_ICONS[x.id] }))
}

/** Chips del compositor de Code: entorno, carpeta, modelo y modo (permisos). Un chip sin dato no se muestra. */
export function composerChips({ isolated, sandboxKnown, folderName, folderPath, model, permission }) {
  const chips = []
  if (sandboxKnown) chips.push({ id: 'env', key: isolated ? 'pane.term_isolated' : 'pane.term_normal', on: !!isolated })
  if (folderName) chips.push({ id: 'folder', text: folderName, title: folderPath || folderName })
  chips.push({ id: 'model', ...(model ? { text: model } : { key: 'chip.model_auto' }) })
  if (permission) chips.push({ id: 'mode', key: labelKey(permission), title: descKey(permission) })
  return chips
}

/** Atajos del panel de paneles (los muestra la paleta de comandos). */
export const DOCK_SHORTCUTS = [['pal.sc_dock', ['`']], ['pal.sc_dock_max', ['Shift', 'M']]]   // con Ctrl/⌘ delante
