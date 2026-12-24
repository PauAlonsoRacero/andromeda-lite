/** 1.2 · gráficos interactivos y animaciones: lógica pura (sin DOM). El recorrido en navegador está en tests/e2e/viz_flow.py. */
import test from 'node:test'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { deflateSync } from 'node:zlib'
import { checkChart, lintChart, parseChart } from '../src/services/chartspec.js'
import { brushSpec, maskSpec, parsePartial, switchType, switchableTypes, vizCommand } from '../src/services/vizops.js'
import { compile } from '../src/viz/expr.js'
import { defaults, frame, makeClock, markerAt, parseMotion } from '../src/viz/motion.js'
import { CONCEPTS } from '../src/viz/concepts.js'
import { makeApng, readChunks } from '../src/viz/apng.js'

const leer = (p) => JSON.parse(readFileSync(new URL(p, import.meta.url), 'utf8'))
const barras = checkChart({ type: 'bar', title: 'Ventas de Acme', unit: '€', labels: ['Acme', 'Globex'], series: [{ name: 'Marta', values: [10, 20] }] }).spec

for (const c of leer('../../tests/fixtures/viz/contrato.json')) test(`contrato común con Python: ${c.nombre}`, () => {
  const r = parseChart(c.texto || JSON.stringify(c.raw))
  assert.equal(r.ok, c.ok, r.error)
  if (c.ok) assert.deepEqual(lintChart(r.spec), c.avisos)
  if (c.titulo) assert.equal(r.spec.title, c.titulo)
})

test('a medio escribir: solo se dibujan los puntos completos', () => {
  const t = '{"type":"bar","labels":["a","b","c"],"series":[{"name":"s","values":[10,20,3'
  assert.deepEqual(parsePartial(t).series[0].values, [10, 20])                 // el 3 puede acabar siendo 30
  assert.equal(parsePartial('{"type":"bar","labels":["a"'), null)
  assert.equal(parsePartial('{"type":"pie","labels":["a","b","c"],"series":[{"values":[1,2,3'), null)
})

test('cambiar de tipo no pierde datos y solo ofrece lo que tiene sentido', () => {
  assert.deepEqual(switchableTypes(barras), ['bar', 'line', 'pie'])
  assert.deepEqual(switchType(barras, 'line').series, barras.series)
  const neg = checkChart({ type: 'bar', labels: ['a', 'b'], series: [{ values: [1, -1] }] }).spec
  assert.ok(!switchableTypes(neg).includes('pie'))
})

test('ocultar nombres los quita de todas partes y conserva las cifras', () => {
  const s = checkChart({ ...barras, title: 'Acme gana; escribe a ana@acme.es o al 612 345 678', annotations: [{ kind: 'event', at: 'Acme', text: 'Acme sube' }] }).spec
  const m = maskSpec({ ...s, source: { file: 'clientes.csv' } }), texto = JSON.stringify(m)
  for (const x of ['Acme', 'Globex', 'Marta', 'ana@', '612 345', 'clientes.csv']) assert.ok(!texto.includes(x), x)
  assert.deepEqual(m.series[0].values, [10, 20])
  assert.equal(m.annotations[0].at, m.labels[0])
  assert.deepEqual(maskSpec({ ...s, labels: ['ene', 'marzo 2026'] }).labels, ['ene', 'marzo 2026'])
  assert.ok(!maskSpec({ ...s, labels: ['ene', 'feb'], annotations: [] }).title.includes('612'))
  for (const l of [['Marta', 'Mario'], ['Abril', 'Lucía'], ['Julio', 'Marc']]) assert.ok(!l.some(x => JSON.stringify(maskSpec({ ...s, labels: l, annotations: [] })).includes(x)), l)
})

test('selección enlazada desde el cubo', () => {
  const spec = { labels: ['ene', 'feb', 'mar'], source: { agg: 'sum' } }
  const cubo = { pairs: { '0>1': [['Norte', 'ene', 10, 1, 10, 10], ['Sur', 'feb', 50, 1, 50, 50]] } }
  assert.deepEqual(brushSpec(cubo, 0, 'Norte', 1, spec), { labels: ['ene', 'feb', 'mar'], values: [10, 0, 0] })
  assert.deepEqual(brushSpec(cubo, 0, 'Norte', 1, { ...spec, source: { agg: 'avg' } }), { labels: ['ene'], values: [10] })
  assert.equal(brushSpec(cubo, 1, 'ene', 0, spec), null)
})

test('voz: solo órdenes cortas y completas', () => {
  for (const [t, cmd] of [['Pausa.', 'pause'], ['pasa a barras', 'bar'], ['switch to line', 'line'], ['siguiente paso', 'next']]) assert.equal(vizCommand(t)?.cmd, cmd, t)
  assert.deepEqual(vizCommand('elige el Norte', ['Norte', 'Sur']), { cmd: 'select', label: 'Norte' })
  for (const t of ['haz una pausa y explícame la caída', 'elige Marte', 'qué barras son más altas']) assert.equal(vizCommand(t, ['Norte']), null, t)
})

test('fórmulas: aritmética correcta y nada fuera de la lista', () => {
  const v = (s, o = {}) => compile(s, new Set(Object.keys(o)))(o)
  assert.equal(v('2+3*4^2'), 50); assert.equal(v('-2^2'), -4); assert.equal(v('x>1?10:20', { x: 2 }), 10)
  assert.equal(v('clamp(5,0,1)+mix(0,10,0.5)'), 6)
  for (const s of ['constructor', 'x.y', 'fetch(1)', 'sin', 'sin(1,2)', '1;2', '"a"', '__proto__', 'toString()', '1+', '(1', 'a=1', '('.repeat(60) + '1']) assert.throws(() => compile(s, new Set(['x'])), undefined, s)
})

test('escenas no válidas se rechazan con motivo', () => {
  const base = { duration: 2, nodes: [{ type: 'circle', x: 1, y: 1 }] }
  assert.ok(parseMotion(base).ok)
  for (const m of [{ ...base, duration: 1e9 }, { ...base, nodes: [] }, { ...base, nodes: [{ type: 'html' }] }, { ...base, nodes: [{ type: 'circle', x: '=nada', y: 1 }] },
    { ...base, nodes: Array(20).fill({ type: 'circle', x: 1, y: 1, repeat: 400 }) }, { concept: 'toString' }, { ...base, params: [{ id: 't', min: 0, max: 1, value: 0 }] }, 'x', '[]']) assert.equal(parseMotion(m, CONCEPTS).ok, false, JSON.stringify(m).slice(0, 80))
})

// 20 conceptos × 3 instantes. Si un cambio es a propósito: ACTUALIZAR_FOTOGRAMAS=1 node --test test/viz.test.mjs
test('60 fotogramas de referencia', () => {
  const ruta = new URL('./fixtures/viz-fotogramas.json', import.meta.url), hoy = {}
  assert.equal(Object.keys(CONCEPTS).length, 20)
  for (const id of Object.keys(CONCEPTS)) {
    const { scene } = parseMotion({ concept: id }, CONCEPTS)
    hoy[id] = [0, 0.5, 1].map(k => {
      const f = frame(scene, defaults(scene), scene.duration * k)
      assert.ok(f.length, `${id} vacío en ${k}`)
      // Un decimal de píxel: los senos de cada procesador difieren en las últimas cifras.
      return createHash('sha256').update(JSON.stringify(f, (_, v) => (typeof v === 'number' ? Math.round(v * 10) / 10 + 0 : v))).digest('hex').slice(0, 16)
    })
  }
  if (process.env.ACTUALIZAR_FOTOGRAMAS) writeFileSync(ruta, JSON.stringify(hoy, null, 1) + '\n')
  assert.deepEqual(hoy, JSON.parse(readFileSync(ruta, 'utf8')))
})

test('cifras de los conceptos contra su fórmula conocida', () => {
  const texto = (id, params, t, i = 0) => { const { scene } = parseMotion({ concept: id, params }, CONCEPTS); return frame(scene, defaults(scene), t).filter(d => d.k === 'text')[i].text }
  assert.match(texto('projectile', { v: 20, ang: 45 }, 1), /40\.77$/)                              // v²·sen(2θ)/g
  assert.match(texto('bayes', { prev: 0.02, sens: 0.95, esp: 0.95 }, 1), /27\.9$/)
  assert.match(texto('compound', { r: 5 }, 6), /4\.32$/)                                           // 1,05^30
  assert.match(texto('pendulum', { L: 2 }, 0), /2\.84$/)
})

test('reloj: se para solo, no arrastra pausas largas y respeta la velocidad', () => {
  const s = parseMotion({ duration: 2, nodes: [{ type: 'circle', x: 1, y: 1 }], markers: [{ t: 1, text: 'b' }, { t: 0, text: 'a' }] }).scene, c = makeClock(s)
  assert.equal(c.tick(0), false)
  c.play(); c.tick(0); c.tick(500); assert.equal(c.t, 0.5)
  c.tick(600_000); assert.equal(c.t, 1.5)                                                           // pestaña dormida: 1 s como mucho
  c.speed(4); c.tick(600_500); assert.equal(c.t, 2); assert.equal(c.playing, false)
  assert.equal(c.tick(700_000), false)
  c.play(); assert.equal(c.t, 0); c.next(); assert.equal(c.t, 1)
  assert.deepEqual([0.5, 1.5].map(t => markerAt(s, t)), ['a', 'b'])
})

test('PNG animado con la estructura del formato', () => {
  const u32 = (n) => [n >>> 24, (n >>> 16) & 255, (n >>> 8) & 255, n & 255]
  const trozo = (t, d) => [...u32(d.length), ...Buffer.from(t), ...d, 0, 0, 0, 0]
  const png = (px) => new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10, ...trozo('IHDR', [...u32(1), ...u32(1), 8, 6, 0, 0, 0]), ...trozo('IDAT', deflateSync(Buffer.from([0, ...px]))), ...trozo('IEND', [])])
  const c = readChunks(makeApng([png([1, 2, 3, 255]), png([4, 5, 6, 255])], 15, false))
  assert.deepEqual(c.map(x => x.type), ['IHDR', 'acTL', 'fcTL', 'IDAT', 'fcTL', 'fdAT', 'IEND'])
  assert.deepEqual([...c[1].data], [0, 0, 0, 2, 0, 0, 0, 1])
  assert.throws(() => readChunks(new Uint8Array(20)))
})

test('los ejemplos que lee el modelo en la skill se dibujan', () => {
  const dir = '../../config/skills/graficos-en-la-respuesta/', txt = (f) => readFileSync(new URL(dir + f, import.meta.url), 'utf8')
  const graficos = [...txt('SKILL.md').matchAll(/```chart\n(.*?)\n```/gs)], anim = txt('references/animaciones.md')
  assert.equal(graficos.length, 2)
  for (const [, t] of graficos) assert.ok(parseChart(t).ok, t)
  for (const [, t] of anim.matchAll(/```motion\n(.*?)\n```/gs)) assert.equal(parseMotion(t, CONCEPTS).error, undefined)
  assert.deepEqual([...anim.matchAll(/^\| `(\w+)` \|/gm)].map(m => m[1]).sort(), Object.keys(CONCEPTS).sort())
  for (const [, id, p] of anim.matchAll(/^\| `(\w+)` \| (.*) \|$/gm)) assert.deepEqual([...p.matchAll(/`(\w+)`/g)].map(m => m[1]), CONCEPTS[id].params.map(x => x.id), id)
})
