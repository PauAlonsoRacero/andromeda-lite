// keybindingsfile.js — CC-27: aplica `keybindings.json` (servidor) al registro de comandos. El registro valida de verdad (reservadas, conflictos,
// ámbito, «la aprobación no tiene tecla»); el archivo manda sobre el perfil local solo si existe. Devuelve { applied, rejected } o null.
export async function applyKeybindingsFile(registry, fetchFn = globalThis.fetch) {
  try {
    const r = await fetchFn('/api/cc/keybindings')
    if (!r?.ok) return null
    const d = await r.json()
    if (!d?.exists) return null
    const res = registry.importProfile(d.profile)
    return { applied: res.applied, rejected: [...(d.rejected || []), ...res.rejected] }
  } catch { return null }
}
