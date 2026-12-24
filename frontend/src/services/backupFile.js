/** backupFile.js — respaldo de chats en un archivo: descarga por el navegador y vuelta de los recuerdos. Sale de stores/chat.js (tope de tamaño). */
export function downloadBackup(conversations, memories) {
  const data = {
    app: 'andromeda', version: 2, exported_at: new Date().toISOString(),
    conversations, memories,
  }
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `andromeda-backup-${new Date().toISOString().slice(0,10)}.json`
  a.click()
  URL.revokeObjectURL(url)
}

/** Restaura los recuerdos de un respaldo (formato v2 o posterior). Devuelve cuántos. */
export async function restoreMemories(memories) {
  let memAdded = 0
  if (Array.isArray(memories) && memories.length) {
    try {
      const { default: axios } = await import('axios')
      for (const m of memories) {
        if (!m || !m.content) continue
        await axios.post('/api/memory', {
          content: m.content,
          source: m.source || 'import',
          category: m.category || 'general',
        })
        memAdded++
      }
    } catch {}
  }
  return memAdded
}
