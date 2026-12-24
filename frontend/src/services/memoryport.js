/**
 * memoryport.js — Lote UI-C (Ajustes → Memoria): exportar con formato elegible e importar como propuestas con una vista
 * previa legible (recuentos por estado) en vez de volcar el texto crudo. Lógica pura; las rutas son las de NEW-34.
 */

/** Formatos del menú «Exportar»: el abierto (v2, recomendado) y las copias JSON/Markdown de siempre. */
export const EXPORT_FORMATS = [
  { id: 'v2', url: '/api/memory/export-v2', key: 'uic.mem_fmt_v2' },
  { id: 'json', url: '/api/memory/export?fmt=json', key: 'uic.mem_fmt_json' },
  { id: 'md', url: '/api/memory/export?fmt=md', key: 'uic.mem_fmt_md' },
]

/** Resumen de la vista previa de importación: cuántas nuevas, contradicciones, ya conocidas y descartadas; ids importables. */
export function importSummary(entries) {
  const c = { new: 0, contradiction: 0, same: 0, skipped: 0 }
  const ids = []
  for (const e of entries || []) {
    if (e?.status === 'new' || e?.status === 'contradiction') { c[e.status]++; ids.push(e.id) }
    else if (e?.status === 'same') c.same++
    else c.skipped++
  }
  return { ...c, ids, total: (entries || []).length }
}

/** ¿Parece un archivo exportado en formato abierto? (cabecera YAML con andromeda_memory: 2). Solo para avisar antes. */
export const looksPortable = (text) => /^\s*---\s*\n[\s\S]*?andromeda_memory:\s*2\b/.test(String(text || ''))
