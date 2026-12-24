// dailyReport.js — NEW-44: fuentes del informe diario en texto («rss URL [nombre]» / «folder RUTA [nombre]», una por línea). Puro.
export function parseSources(text) {
  const out = []
  for (const raw of String(text || '').split('\n')) {
    const l = raw.trim()
    if (!l) continue
    const [kind, where, ...name] = l.split(/\s+/)
    if (kind === 'rss') out.push({ kind, url: where || '', name: name.join(' ') })
    else if (kind === 'folder') out.push({ kind, path: where || '', name: name.join(' ') })
  }
  return out
}

export function formatSources(list) {
  return (list || []).map(s => [s.kind, s.kind === 'rss' ? s.url : s.path, s.name].filter(Boolean).join(' ')).join('\n')
}
