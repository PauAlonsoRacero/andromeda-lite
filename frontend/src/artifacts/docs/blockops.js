/**
 * blockops.js — ART2-006/009: operaciones por bloque en el cliente (lógica pura, sin DOM; se prueba con `node --test`).
 *
 * Cada bloque lleva un id estable (`b…`). El editor ya no manda `set /blocks` entero: calcula el diff del usuario por bloque
 * (borrar, mover, insertar, modificar) y manda operaciones acotadas que el servidor resuelve POR ID (así un cambio del agente en el
 * párrafo 7 y uno del usuario en el 3 no chocan aunque se inserten o borren otros entre medias). Los cambios remotos se mezclan con lo
 * que la persona está escribiendo con una mezcla de tres vías por id: solo se tocan los bloques que la persona no ha tocado.
 */
import { BID_RE } from './docmodel.js'

const HEX = '0123456789abcdef'
/** Id de bloque nuevo («b» + 8 hex), distinto de los usados. `rnd` inyectable en las pruebas. */
export function newBid(used = new Set(), rnd = Math.random) {
  for (;;) {
    let s = 'b'
    for (let i = 0; i < 8; i++) s += HEX[Math.floor(rnd() * 16)]
    if (!used.has(s)) return s
  }
}

/** Firma del contenido de un bloque sin su id (claves ordenadas: dos bloques iguales dan la misma firma). */
export function sig(b) {
  const o = {}
  for (const k of Object.keys(b || {}).sort()) if (k !== 'id') o[k] = b[k]
  return JSON.stringify(o)
}

/** Copia con id válido y único en todos los bloques (el primero que repite un id lo conserva). */
export function assignIds(blocks, rnd = Math.random) {
  const used = new Set()
  return (blocks || []).map((b) => {
    let id = b?.id
    if (typeof id !== 'string' || !BID_RE.test(id) || used.has(id)) id = newBid(used, rnd)
    used.add(id)
    return { ...b, id }
  })
}

const idList = (bs) => bs.map((b) => b.id)

/**
 * Diff por bloque entre `base` (último estado del servidor) y `cur` (lo que hay en el editor). Ambos con ids.
 * Devuelve operaciones para POST /api/art/{id}/blocks, en este orden: borrar, reordenar/insertar y modificar.
 */
export function diffBlocks(base, cur) {
  const baseMap = new Map(base.map((b) => [b.id, b]))
  const curIds = new Set(cur.map((b) => b.id))
  const ops = []
  const deleted = base.filter((b) => !curIds.has(b.id))
  for (const b of deleted) ops.push({ op: 'block_delete', id: b.id })
  // Reordenación mínima: los que ya están en orden relativo (subsecuencia creciente más larga) no se mueven.
  const rest = base.filter((b) => curIds.has(b.id))
  const posInBase = new Map(rest.map((b, i) => [b.id, i]))
  const common = cur.filter((b) => posInBase.has(b.id))
  const keep = lisKeep(common.map((b) => posInBase.get(b.id)))
  const keepIds = new Set(common.filter((_, k) => keep.has(k)).map((b) => b.id))
  const real = rest.map((b) => b.id)                                    // orden «real» del documento al ir aplicando operaciones
  cur.forEach((b, i) => {
    const after = i ? cur[i - 1].id : null
    if (baseMap.has(b.id)) {
      if (keepIds.has(b.id)) return
      ops.push({ op: 'block_move', id: b.id, after })
      real.splice(real.indexOf(b.id), 1)
      real.splice(after ? real.indexOf(after) + 1 : 0, 0, b.id)
    } else {
      ops.push({ op: 'block_insert', after, block: b })
      real.splice(after ? real.indexOf(after) + 1 : 0, 0, b.id)
    }
  })
  for (const b of cur) {
    const o = baseMap.get(b.id)
    if (o && sig(o) !== sig(b)) {
      const { id, ...value } = b
      ops.push({ op: 'block_set', id, value })
    }
  }
  return ops
}

/** Índices de `seq` que forman la subsecuencia estrictamente creciente más larga. */
function lisKeep(seq) {
  const tails = [], tailIdx = [], prev = new Array(seq.length).fill(-1)
  seq.forEach((v, k) => {
    let lo = 0, hi = tails.length
    while (lo < hi) { const m = (lo + hi) >> 1; if (tails[m] < v) lo = m + 1; else hi = m }
    tails[lo] = v; tailIdx[lo] = k
    prev[k] = lo ? tailIdx[lo - 1] : -1
  })
  const keep = new Set()
  let k = tailIdx.length ? tailIdx[tailIdx.length - 1] : -1
  while (k !== -1) { keep.add(k); k = prev[k] }
  return keep
}

/** Aplica las mismas operaciones sobre una lista local (réplica del servidor: pruebas y vista previa optimista). */
export function applyBlockOps(blocks, ops) {
  let L = blocks.map((b) => ({ ...b }))
  const at = (id) => { const i = L.findIndex((b) => b.id === id); if (i < 0) throw new Error(`bloque ${id} no existe`); return i }
  const pos = (a) => (a == null || a === 'start' ? 0 : a === 'end' ? L.length : at(a) + 1)
  for (const o of ops) {
    if (o.op === 'block_delete') L.splice(at(o.id), 1)
    else if (o.op === 'block_set') { const i = at(o.id); L[i] = o.value ? { ...o.value, id: o.id } : { ...L[i], ...o.fields } }
    else if (o.op === 'block_insert') L.splice(pos(o.after), 0, { ...o.block })
    else if (o.op === 'block_move') { const [b] = L.splice(at(o.id), 1); L.splice(pos(o.after), 0, b) }
  }
  return L
}

/**
 * Mezcla de tres vías por id. `base` = lo último que el editor sabe del servidor, `local` = lo que hay ahora en el editor,
 * `remote` = el servidor ahora. Devuelve:
 *   merged    lo que debe mostrar el editor (local + cambios remotos en bloques que la persona NO tocó);
 *   base      la nueva base (los bloques remotos ya absorbidos), para que el siguiente diff no los reenvíe;
 *   conflicts ids que cambiaron en los dos lados (se quedan los de la persona; el servidor lo marcará al guardar).
 * El reordenamiento remoto no se aplica mientras hay edición local (la persona manda sobre el orden que ve).
 */
export function mergeRemote(base, local, remote) {
  const bMap = new Map(base.map((b) => [b.id, b])), rMap = new Map(remote.map((b) => [b.id, b]))
  const lMap = new Map(local.map((b) => [b.id, b]))
  const merged = [], conflicts = []
  const newBase = new Map(bMap)
  for (const L of local) {
    const B = bMap.get(L.id), R = rMap.get(L.id)
    const localChanged = !B || sig(L) !== sig(B)
    if (!B) { merged.push(L); continue }                                   // nuevo en local: aún no está en el servidor
    if (!R) {                                                             // borrado en remoto
      if (!localChanged) { newBase.delete(L.id); continue }
      conflicts.push(L.id); merged.push(L); continue
    }
    const remoteChanged = sig(R) !== sig(B)
    if (!remoteChanged) { merged.push(L); continue }
    if (!localChanged) { merged.push(R); newBase.set(L.id, R); continue }
    if (sig(L) === sig(R)) { merged.push(L); newBase.set(L.id, R); continue }   // los dos llegaron a lo mismo
    conflicts.push(L.id); merged.push(L)
  }
  // insertados en remoto: junto a su predecesor remoto (si sigue en el editor), si no al principio
  remote.forEach((R, i) => {
    if (bMap.has(R.id) || lMap.has(R.id)) return
    const prev = i ? remote[i - 1].id : null
    const at = prev ? merged.findIndex((b) => b.id === prev) : -1
    merged.splice(at + 1, 0, R)
    newBase.set(R.id, R)
  })
  const baseOut = [...newBase.values()].sort((a, b) => remote.findIndex((x) => x.id === a.id) - remote.findIndex((x) => x.id === b.id))
  return { merged, base: baseOut.length ? baseOut : remote, conflicts }
}

/**
 * Plan mínimo para llevar el DOM del editor de `from` a `to` (listas con ids): solo se tocan los elementos que cambian, así el cursor y la
 * selección de los demás bloques no se mueven. Pasos: {op:'replace'|'remove'|'insert', id, after?, block?}.
 */
export function planDomSync(from, to) {
  const steps = []
  const toIds = new Set(idList(to)), fromMap = new Map(from.map((b) => [b.id, b]))
  for (const b of from) if (!toIds.has(b.id)) steps.push({ op: 'remove', id: b.id })
  to.forEach((b, i) => {
    const o = fromMap.get(b.id)
    if (!o) steps.push({ op: 'insert', id: b.id, after: i ? to[i - 1].id : null, block: b })
    else if (sig(o) !== sig(b)) steps.push({ op: 'replace', id: b.id, block: b })
  })
  return steps
}

/** Referencia estructurada a una selección de un bloque (ART2-009). El rango solo se manda si el bloque no tiene formato en línea. */
export function blockRef(block, revision, { start, end } = {}) {
  const text = String(block?.text || '')
  const plain = !/[*`]/.test(text)
  const ref = { kind: 'block', block: block.id, base_revision: revision }
  if (plain && Number.isInteger(start) && Number.isInteger(end) && start >= 0 && end >= start && end <= text.length && end > start) { ref.start = start; ref.end = end }
  return ref
}

/** Texto corto del bloque para el chip «Editando: …» (sin marcas de formato, recortado). */
export const snippetOf = (block, n = 80) => String(block?.text || (block?.items || []).map((i) => (typeof i === 'string' ? i : i?.text || '')).join(' ') || '')
  .replace(/[*`]/g, '').trim().slice(0, n)
