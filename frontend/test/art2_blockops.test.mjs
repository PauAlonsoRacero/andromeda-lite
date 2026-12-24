// ART2-006/009 (A4): ids de bloque, diff del usuario por bloque, mezcla con cambios remotos y referencia de selección.
import test from 'node:test'
import assert from 'node:assert/strict'
import { newBid, sig, assignIds, diffBlocks, applyBlockOps, mergeRemote, planDomSync, blockRef, snippetOf } from '../src/artifacts/docs/blockops.js'
import { blocksToHtml, nodeToBlocks, BID_RE } from '../src/artifacts/docs/docmodel.js'

const P = (id, text) => ({ type: 'paragraph', text, id })
const doc = (n) => Array.from({ length: n }, (_, i) => P(`bpar000${i + 1}`.slice(0, 9), `párrafo ${i + 1}`))
const ids = (bs) => bs.map((b) => b.id)

// mini-DOM con la forma que lee nodeToBlocks
const txt = (t) => ({ nodeType: 3, nodeName: '#text', textContent: t, childNodes: [] })
const el = (name, attrs = {}, kids = []) => ({ nodeType: 1, nodeName: name.toUpperCase(), childNodes: kids, textContent: kids.map((k) => k.textContent).join(''), getAttribute: (k) => (k in attrs ? attrs[k] : null) })

function rng(seed) { let s = seed; return () => { s = (s * 1664525 + 1013904223) % 4294967296; return s / 4294967296 } }

test('ids: newBid cumple el patrón del servidor y no repite', () => {
  const used = new Set(['b00000000'])
  for (let i = 0; i < 200; i++) { const id = newBid(used); assert.match(id, BID_RE); assert.ok(!used.has(id)); used.add(id) }
})

test('assignIds: añade los que faltan y rompe duplicados (Enter clona atributos)', () => {
  const r = assignIds([{ type: 'paragraph', text: 'a', id: 'bdup00001' }, { type: 'paragraph', text: 'b', id: 'bdup00001' }, { type: 'paragraph', text: 'c' }])
  assert.equal(new Set(ids(r)).size, 3)
  assert.equal(r[0].id, 'bdup00001')
  assert.ok(r.every((b) => BID_RE.test(b.id)))
})

test('DOM ↔ bloques: data-bid sobrevive al viaje y un id repetido solo vale para el primero', () => {
  const blocks = [P('baaaaaa01', 'uno'), { type: 'heading', level: 2, text: 'Título', id: 'baaaaaa02' }, { type: 'list', items: ['x', 'y'], id: 'baaaaaa03' }, { type: 'page_break', id: 'baaaaaa04' }]
  const html = blocksToHtml(blocks)
  for (const b of blocks) assert.ok(html.includes(`data-bid="${b.id}"`), b.id)
  assert.ok(html.includes('data-keep="baaaaaa04"'))
  const root = { childNodes: [el('p', { 'data-bid': 'baaaaaa01' }, [txt('uno')]), el('h2', { 'data-bid': 'baaaaaa02' }, [txt('Título')]),
    el('ul', { 'data-bid': 'baaaaaa03' }, [el('li', {}, [txt('x')]), el('li', {}, [txt('y')])]), el('div', { 'data-keep': 'baaaaaa04' }, [txt('— salto —')])] }
  const back = nodeToBlocks(root, blocks)
  assert.deepEqual(back.map((b) => b.id), ['baaaaaa01', 'baaaaaa02', 'baaaaaa03', 'baaaaaa04'])
  assert.deepEqual(back.map((b) => b.type), ['paragraph', 'heading', 'list', 'page_break'])
  // Enter divide un párrafo: el navegador clona data-bid
  const split = nodeToBlocks({ childNodes: [el('p', { 'data-bid': 'baaaaaa01' }, [txt('uno')]), el('p', { 'data-bid': 'baaaaaa01' }, [txt('dos')])] })
  assert.equal(split[0].id, 'baaaaaa01')
  assert.equal(split[1].id, undefined)
})

test('sin ids el modelo sigue igual (documentos antiguos)', () => {
  const root = { childNodes: [el('p', {}, [txt('hola')])] }
  assert.deepEqual(nodeToBlocks(root), [{ type: 'paragraph', text: 'hola' }])
  assert.ok(!blocksToHtml([{ type: 'paragraph', text: 'x' }]).includes('data-bid'))
})

test('diff: el usuario edita el párrafo 3 → una sola operación block_set', () => {
  const base = doc(8)
  const cur = base.map((b, i) => (i === 2 ? { ...b, text: 'tres editado' } : b))
  assert.deepEqual(diffBlocks(base, cur), [{ op: 'block_set', id: base[2].id, value: { type: 'paragraph', text: 'tres editado' } }])
})

test('diff: sin cambios no hay operaciones', () => { assert.deepEqual(diffBlocks(doc(5), doc(5)), []) })

test('diff: insertar, borrar y mover generan operaciones mínimas y reproducibles', () => {
  const base = doc(5)
  const nuevo = P('bnuevo001', 'nuevo')
  const cur = [base[0], nuevo, base[2], base[3], base[1]]            // 2 se mueve al final, 5 se borra, uno nuevo tras el 1
  const ops = diffBlocks(base, cur)
  assert.equal(ops.filter((o) => o.op === 'block_delete').length, 1)
  assert.equal(ops.filter((o) => o.op === 'block_insert').length, 1)
  assert.ok(ops.filter((o) => o.op === 'block_move').length <= 1)
  assert.deepEqual(applyBlockOps(base, ops), cur)
})

test('diff: una sola tecla de reordenación no mueve a todos (subsecuencia más larga)', () => {
  const base = doc(6)
  const cur = [base[1], base[2], base[3], base[4], base[5], base[0]]
  const ops = diffBlocks(base, cur)
  assert.equal(ops.length, 1)
  assert.deepEqual(applyBlockOps(base, ops), cur)
})

test('diff: propiedad (200 casos al azar): aplicar el diff a la base reproduce lo editado', () => {
  const r = rng(7)
  for (let c = 0; c < 200; c++) {
    const n = 1 + Math.floor(r() * 9)
    const base = Array.from({ length: n }, (_, i) => P(`b${String(c).padStart(3, '0')}${String(i).padStart(4, '0')}`.slice(0, 10), `t${i}`))
    let cur = base.filter(() => r() > 0.25)
    for (let i = cur.length - 1; i > 0; i--) if (r() > 0.7) { const j = Math.floor(r() * (i + 1)); [cur[i], cur[j]] = [cur[j], cur[i]] }
    cur = cur.map((b) => (r() > 0.7 ? { ...b, text: b.text + '!' } : b))
    for (let k = 0; k < Math.floor(r() * 3); k++) cur.splice(Math.floor(r() * (cur.length + 1)), 0, P(`bnew${c}x${k}`.slice(0, 10), `nuevo${k}`))
    if (!cur.length) cur = [P('bonly00001', 'solo')]
    assert.deepEqual(applyBlockOps(base, diffBlocks(base, cur)), cur, `caso ${c}`)
  }
})

test('mezcla: usuario edita el 3 y el agente el 7 → ambos se ven y la base absorbe lo remoto', () => {
  const base = doc(8)
  const local = base.map((b, i) => (i === 2 ? { ...b, text: 'usuario' } : b))
  const remote = base.map((b, i) => (i === 6 ? { ...b, text: 'agente' } : b))
  const m = mergeRemote(base, local, remote)
  assert.deepEqual(m.conflicts, [])
  assert.equal(m.merged[2].text, 'usuario'); assert.equal(m.merged[6].text, 'agente')
  assert.equal(m.base[6].text, 'agente'); assert.equal(m.base[2].text, 'párrafo 3')
  // el siguiente diff local solo manda lo del usuario
  assert.deepEqual(diffBlocks(m.base, m.merged).map((o) => o.id), [base[2].id])
})

test('mezcla: los dos editan el 3 → conflicto, se queda lo de la persona', () => {
  const base = doc(5)
  const local = base.map((b, i) => (i === 2 ? { ...b, text: 'usuario' } : b))
  const remote = base.map((b, i) => (i === 2 ? { ...b, text: 'agente' } : b))
  const m = mergeRemote(base, local, remote)
  assert.deepEqual(m.conflicts, [base[2].id])
  assert.equal(m.merged[2].text, 'usuario')
  assert.equal(m.base[2].text, 'párrafo 3')                           // la base no absorbe: el servidor lo marcará al guardar
})

test('mezcla: el agente inserta y borra mientras la persona escribe en otro bloque', () => {
  const base = doc(5)
  const local = base.map((b, i) => (i === 4 ? { ...b, text: 'escribiendo' } : b))
  const remote = [base[0], P('bagente01', 'insertado por el agente'), base[1], base[3], base[4]]      // borra el 3
  const m = mergeRemote(base, local, remote)
  assert.deepEqual(m.merged.map((b) => b.text), ['párrafo 1', 'insertado por el agente', 'párrafo 2', 'párrafo 4', 'escribiendo'])
  assert.deepEqual(m.conflicts, [])
  // borrado remoto de un bloque que la persona editó → conflicto y se conserva
  const m2 = mergeRemote(base, local, [base[0], base[1], base[2], base[3]])
  assert.deepEqual(m2.conflicts, [base[4].id]); assert.equal(m2.merged[4].text, 'escribiendo')
})

test('plan de DOM: solo se tocan los elementos que cambian (el cursor de los demás no se mueve)', () => {
  const from = doc(5)
  const to = [from[0], { ...from[1], text: 'otro' }, from[3], P('bnuevo002', 'nuevo'), from[4]]
  assert.deepEqual(planDomSync(from, to), [
    { op: 'remove', id: from[2].id },
    { op: 'replace', id: from[1].id, block: to[1] },
    { op: 'insert', id: 'bnuevo002', after: from[3].id, block: to[3] },
  ])
  assert.deepEqual(planDomSync(from, from), [])
})

test('referencia de selección: bloque+rango solo si no hay formato en línea; siempre con revisión base', () => {
  const b = P('bsel000001', 'texto plano largo')
  assert.deepEqual(blockRef(b, 4, { start: 0, end: 5 }), { kind: 'block', block: 'bsel000001', base_revision: 4, start: 0, end: 5 })
  assert.deepEqual(blockRef(b, 4), { kind: 'block', block: 'bsel000001', base_revision: 4 })
  assert.deepEqual(blockRef(b, 4, { start: 3, end: 999 }), { kind: 'block', block: 'bsel000001', base_revision: 4 })
  assert.deepEqual(blockRef({ ...b, text: 'con **negrita**' }, 4, { start: 0, end: 3 }), { kind: 'block', block: 'bsel000001', base_revision: 4 })
  assert.equal(snippetOf({ text: 'con **negrita** y `código`' }), 'con negrita y código')
  assert.equal(sig({ id: 'x', b: 1, a: 2 }), sig({ a: 2, b: 1, id: 'y' }))
})
