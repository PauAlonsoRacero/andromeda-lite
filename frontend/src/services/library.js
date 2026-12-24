export function libraryType(path) {
  if (/(?:\.tokens|design[-_.]system)\.json$/i.test(path)) return 'system'
  const ext = path.split('.').pop().toLowerCase()
  if (/^(docx?|md|txt|odt|pdf|rtf)$/.test(ext)) return 'docs'
  if (/^(pptx?|odp)$/.test(ext)) return 'slides'
  if (/^(xlsx?|ods)$/.test(ext)) return 'sheet'
  if (/^(csv|tsv|json|parquet)$/.test(ext)) return 'data'
  if (/^(jpg|jpeg|png|gif|webp|svg)$/.test(ext)) return 'design'
  if (/^html?$/.test(ext)) return 'page'
  return 'other'
}

export function accepts(type, meta, pinned, options, now = new Date()) {
  if (options.types.length && !options.types.includes(type)) return false
  if (options.pinned && !pinned) return false
  if (options.status !== 'all' && !!meta?.archived !== (options.status === 'archived')) return false
  if (!options.date) return true
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  if (options.date === 'week') start.setDate(start.getDate() - (start.getDay() + 6) % 7)
  if (options.date === 'month') start.setDate(1)
  return meta?.opened >= start && meta.opened <= now
}

export function rekey(map, from, to) {
  const next = { ...map }
  if (to && Object.hasOwn(map, from)) next[to] = map[from]
  delete next[from]
  return next
}

// Solid's For uses object identity. Reuse unchanged flat API rows across refreshes.
export function stableRows(previous, rows, key) {
  const prior = new Map((previous || []).map(row => [row[key], row]))
  return rows.map(row => {
    const old = prior.get(row[key])
    return old && Object.keys(old).length === Object.keys(row).length &&
      Object.keys(row).every(k => old[k] === row[k]) ? old : row
  })
}

export function destinations(dirs, path, term, rootLabel) {
  const parent = path.slice(0, path.lastIndexOf('/') + 1)
  const needle = term.trim().toLocaleLowerCase()
  return [...new Set(['/', ...dirs.map(dir => dir.replace(/\/+$/, ''))])]
    .filter(id => id && (id === '/' ? '' : id + '/') !== parent)
    .map(id => ({ id, label: id === '/' ? rootLabel : id }))
    .filter(item => item.label.toLocaleLowerCase().includes(needle))
}
