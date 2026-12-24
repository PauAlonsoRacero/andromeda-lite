import { test } from 'node:test'
import assert from 'node:assert/strict'
import { deriveProgress, ProgressIndex, ST, ALLOWED, matchSteps, similarity, normText, cutSeq, initialNav, navSelect, navView, navBackToLive,
  workSince, deriveOutputs, deriveUsed, rowSummary, railPath, railDuration, railPlan, announcement, countLabel, SNAPSHOT_EVERY } from '../src/services/progress.js'

let SEQ = 0
const ev = (type, payload = {}, run = 'r1', seq) => ({ seq: seq ?? ++SEQ, ts: 0, run_id: run, type, payload })
const todo = (steps, run) => ev('todo_update', { steps: steps.map(([text, status]) => ({ text, status })) }, run)
const tool = (name = 'read_file', run = 'r1') => ev('tool_call_finished', { name, ok: true }, run)
const reset = () => { SEQ = 0 }
const plan3 = () => [['Leer los archivos', 'in_progress'], ['Escribir el informe', 'pending'], ['Revisar', 'pending']]
const byText = (p, t) => p.steps.find(s => s.text === t)

// 1 · idempotencia
test('el reducer es idempotente: eventos duplicados y repetidos dan el mismo estado', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }), todo(plan3()), tool(), todo([['Leer los archivos', 'done'], ['Escribir el informe', 'in_progress'], ['Revisar', 'pending']])]
  const a = deriveProgress(evs, Infinity, { runActive: true })
  const b = deriveProgress([...evs, ...evs, evs[2]], Infinity, { runActive: true })
  const idx = new ProgressIndex({ runActive: true }); idx.ingest(evs); idx.ingest(evs); idx.ingest(evs.slice(1, 3))
  const strip = (p) => JSON.stringify(p.steps)
  assert.equal(strip(a), strip(b)); assert.equal(strip(a), strip(idx.seek()))
  assert.equal(a.steps.length, 3)
})

// 2 · identidad estable (≥10 variantes)
const variants = [
  ['mayúsculas y puntuación', [['LEER LOS ARCHIVOS.', 'done'], ['Escribir el informe!', 'in_progress'], ['revisar', 'pending']]],
  ['orden invertido', [['Revisar', 'pending'], ['Escribir el informe', 'in_progress'], ['Leer los archivos', 'done']]],
  ['paso intercalado', [['Leer los archivos', 'done'], ['Preparar entorno', 'pending'], ['Escribir el informe', 'in_progress'], ['Revisar', 'pending']]],
  ['paso eliminado', [['Leer los archivos', 'done'], ['Escribir el informe', 'in_progress']]],
  ['renombrado ligero', [['Leer todos los archivos', 'done'], ['Escribir el informe final', 'in_progress'], ['Revisar', 'pending']]],
  ['espacios extra', [['  Leer   los archivos ', 'done'], ['Escribir  el informe', 'in_progress'], ['Revisar', 'pending']]],
  ['con acentos distintos', [['Leer los archivos', 'done'], ['Escribir el informe', 'in_progress'], ['Revisar ', 'pending']]],
  ['uno nuevo al final', [['Leer los archivos', 'done'], ['Escribir el informe', 'in_progress'], ['Revisar', 'pending'], ['Entregar', 'pending']]],
  ['uno nuevo al principio', [['Planificar', 'done'], ['Leer los archivos', 'done'], ['Escribir el informe', 'in_progress'], ['Revisar', 'pending']]],
  ['sin cambios', [['Leer los archivos', 'done'], ['Escribir el informe', 'in_progress'], ['Revisar', 'pending']]],
]
for (const [name, second] of variants) {
  test(`identidad estable: ${name}`, () => {
    reset()
    const first = deriveProgress([ev('state_change', { state: 'started' }), todo(plan3())], Infinity, { runActive: true })
    const idLeer = byText(first, 'Leer los archivos').id, idEsc = byText(first, 'Escribir el informe').id
    reset()
    const evs = [ev('state_change', { state: 'started' }), todo(plan3()), tool(), todo(second)]
    const p = deriveProgress(evs, Infinity, { runActive: true })
    const leer = p.steps.find(s => normText(s.text).startsWith('leer')), esc = p.steps.find(s => normText(s.text).startsWith('escribir'))
    assert.equal(leer.id, idLeer); assert.equal(esc.id, idEsc)
    assert.equal(leer.status, ST.DONE); assert.equal(esc.status, ST.RUN)
    assert.equal(new Set(p.steps.map(s => s.id)).size, p.steps.length)
  })
}
test('los pasos que desaparecen quedan como descartados en el historial, no en el vivo', () => {
  reset()
  const p = deriveProgress([ev('state_change', { state: 'started' }), todo(plan3()), todo([['Leer los archivos', 'done'], ['Escribir el informe', 'in_progress']])], Infinity, { runActive: true })
  assert.equal(p.steps.length, 2); assert.equal(p.history.length, 1)
  assert.equal(p.history[0].text, 'Revisar'); assert.equal(p.history[0].discarded, true)
})
test('similarity y matchSteps: umbral conservador', () => {
  assert.equal(similarity('Hola mundo', 'hola, mundo!'), 1)
  assert.ok(similarity('Leer archivos', 'Escribir informe') < 0.4)
  const { res } = matchSteps([{ text: 'Leer archivos' }], [{ text: 'Escribir informe final' }])
  assert.equal(res[0], null)
})

// 3 · matriz de transiciones
test('transiciones prohibidas se rechazan y se registran', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }), todo([['A', 'done'], ['B', 'pending']]), tool(), todo([['A', 'in_progress'], ['B', 'pending']])]
  const p = deriveProgress(evs, Infinity, { runActive: true })
  assert.equal(byText(p, 'A').status, ST.DONE)
  assert.deepEqual(p.anomalies.map(a => [a.kind, a.from, a.to]), [['bad_transition', ST.DONE, ST.RUN]])
})
test('matriz: hecho solo permite hecho; fallido→en_curso es reintento con el mismo id y attempt+1', () => {
  assert.deepEqual(ALLOWED[ST.DONE], [ST.DONE])
  assert.ok(ALLOWED[ST.FAIL].includes(ST.RUN))
  reset()
  const evs = [ev('state_change', { state: 'started' }), todo([['A', 'in_progress']]), ev('state_change', { state: 'error' }),
    ev('state_change', { state: 'started' }, 'r2'), todo([['A', 'in_progress']], 'r2')]
  const mid = deriveProgress(evs.slice(0, 3), Infinity, { runActive: false })
  assert.equal(mid.steps[0].status, ST.FAIL)
  const p = deriveProgress(evs, Infinity, { runActive: true })
  assert.equal(p.steps[0].id, mid.steps[0].id); assert.equal(p.steps[0].attempt, 2); assert.equal(p.steps[0].status, ST.RUN)
})
test('step_reopened es la única vía de hecho→en_curso', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }), todo([['A', 'done']]), ev('step_reopened', { step_id: 's1' })]
  const p = deriveProgress(evs, Infinity, { runActive: true })
  assert.equal(p.steps[0].status, ST.RUN); assert.equal(p.steps[0].attempt, 2)
})
test('varios en curso: gana el de menor índice y se registra multiple_in_progress', () => {
  reset()
  const p = deriveProgress([ev('state_change', { state: 'started' }), todo([['A', 'in_progress'], ['B', 'in_progress'], ['C', 'pending']])], Infinity, { runActive: true })
  assert.deepEqual(p.steps.map(s => s.status), [ST.RUN, ST.PEND, ST.PEND])
  assert.equal(p.anomalies[0].kind, 'multiple_in_progress')
})

// 4 · cierre sin estados colgados
for (const [name, state] of [['cancelación', 'cancelled'], ['error', 'error'], ['parada', 'stopped'], ['descartado', 'discarded']]) {
  test(`tras ${name} ningún paso queda en curso`, () => {
    reset()
    const p = deriveProgress([ev('state_change', { state: 'started' }), todo(plan3()), tool(), ev('state_change', { state })], Infinity, { runActive: false })
    assert.equal(p.steps.filter(s => s.status === ST.RUN).length, 0)
    assert.equal(p.liveId, null)
    assert.equal(p.steps[0].status, state === 'error' ? ST.FAIL : ST.INT)
  })
}
test('kill -9 recuperado: ejecución sin estado final y sin trabajo vivo → interrumpido', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }), todo(plan3()), tool()]
  assert.equal(deriveProgress(evs, Infinity, { runActive: true }).steps[0].status, ST.RUN)
  const p = deriveProgress(evs, Infinity, { runActive: false })
  assert.equal(p.steps.some(s => s.status === ST.RUN), false); assert.equal(p.steps[0].status, ST.INT)
})
test('una ejecución anterior sin cerrar se interrumpe al empezar otra', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }, 'a'), todo(plan3(), 'a'), ev('state_change', { state: 'started' }, 'b')]
  assert.equal(deriveProgress(evs, Infinity, { runActive: true }).steps[0].status, ST.INT)
})
test('al terminar bien, lo no tocado pasa a omitido', () => {
  reset()
  const p = deriveProgress([ev('state_change', { state: 'started' }), todo([['A', 'done'], ['B', 'pending']]), ev('state_change', { state: 'done' })], Infinity, { runActive: false })
  assert.deepEqual(p.steps.map(s => s.status), [ST.DONE, ST.SKIP])
})
test('«hecho» sin actividad registrada lleva distintivo; con actividad no', () => {
  reset()
  const a = deriveProgress([ev('state_change', { state: 'started' }), todo([['A', 'in_progress']]), todo([['A', 'done']])], Infinity, { runActive: true })
  assert.equal(a.steps[0].sinActividad, true)
  reset()
  const b = deriveProgress([ev('state_change', { state: 'started' }), todo([['A', 'in_progress']]), tool(), todo([['A', 'done']])], Infinity, { runActive: true })
  assert.equal(b.steps[0].sinActividad, false)
})

// 5 · dos marcadores
test('seleccionar un paso pasado no se mueve cuando llegan 50 eventos; aparece «50 pasos nuevos» y la aprobación sigue visible', () => {
  reset()
  const base = [ev('state_change', { state: 'started' }), todo([['A', 'done'], ['B', 'in_progress'], ['C', 'pending']])]
  let p = deriveProgress(base, Infinity, { runActive: true })
  let nav = navSelect(initialNav(), p.steps[0].id, p)
  const more = []
  for (let i = 0; i < 50; i++) more.push(tool('read_file'))
  more.push(ev('approval', { id: 'x1', name: 'write_file' }))
  more.push(todo([['A', 'done'], ['B', 'done'], ['C', 'in_progress']]))
  const all = [...base, ...more]
  p = deriveProgress(all, Infinity, { runActive: true })
  const v = navView(nav, p, workSince(all, nav.baseSeq))
  assert.equal(v.selectedId, p.steps[0].id); assert.equal(v.readOnly, true); assert.equal(v.newCount, 50); assert.equal(v.showBack, true)
  assert.equal(p.needsYou, true)
  nav = navBackToLive(nav, p)
  const v2 = navView(nav, p, 0)
  assert.equal(v2.selectedId, p.liveId); assert.equal(v2.readOnly, false)
})
test('sin navegar, el seleccionado sigue al vivo; sin ejecución el botón dice «Ir al final»', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }), todo([['A', 'in_progress'], ['B', 'pending']])]
  const p = deriveProgress(evs, Infinity, { runActive: true })
  assert.equal(navView(initialNav(), p).selectedId, p.liveId)
  const q = deriveProgress([...evs, ev('state_change', { state: 'done' })], Infinity, { runActive: false })
  const nav = navSelect(initialNav(), q.steps[0].id, q)
  assert.equal(navView(nav, q, 3).backLabel, 'end')
  assert.equal(navView(initialNav(), q).selectedId, q.lastId)
})

// 6 · cutSeq
test('cutSeq: cierre más reciente en reapertura y reintento; en curso = último evento', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }), todo([['A', 'in_progress'], ['B', 'pending']]), tool(), todo([['A', 'done'], ['B', 'in_progress']]) /*4*/, tool(),
    ev('step_reopened', { step_id: 's1' }) /*6*/, tool(), todo([['A', 'done'], ['B', 'pending']]) /*8*/]
  const p = deriveProgress(evs, Infinity, { runActive: true })
  assert.equal(cutSeq(byText(p, 'A'), p), 8)
  const mid = deriveProgress(evs.slice(0, 5), Infinity, { runActive: true })
  assert.equal(cutSeq(byText(mid, 'A'), mid), 4)
  assert.equal(cutSeq(byText(mid, 'B'), mid), mid.seq)
})
test('Salidas y Usado al terminar el paso p', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }), todo([['A', 'in_progress'], ['B', 'pending']]),
    ev('file_read', { path: 'a.txt' }), todo([['A', 'done'], ['B', 'in_progress']]) /*4*/,
    ev('output_created', { path: 'outputs/x.docx', name: 'x.docx', kind: 'docx', sha256: '1' }), ev('file_read', { path: 'b.txt' }), todo([['A', 'done'], ['B', 'done']])]
  const p = deriveProgress(evs, Infinity, { runActive: false })
  const cutA = cutSeq(byText(p, 'A'), p)
  assert.equal(deriveOutputs(evs, cutA).length, 0); assert.equal(deriveUsed(evs, cutA).docs.count, 1)
  assert.equal(deriveOutputs(evs).length, 1); assert.equal(deriveUsed(evs).docs.count, 2)
})

// 7 · rendimiento
test('seek a un seq con 5000 eventos tarda < 50 ms (medido aquí, no en el equipo de Pau)', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }), todo(plan3())]
  for (let i = 0; i < 4990; i++) evs.push(i % 50 === 0 ? todo([['Leer los archivos', i > 2500 ? 'done' : 'in_progress'], ['Escribir el informe', 'pending'], ['Revisar', 'pending']]) : tool())
  const idx = new ProgressIndex({ runActive: true }); idx.ingest(evs)
  idx.seek()                                    // crea instantáneas
  assert.ok(idx.snaps.length >= 20)
  const t0 = performance.now()
  const p = idx.seek(4000)
  const ms = performance.now() - t0
  assert.ok(ms < 50, `seek tardó ${ms.toFixed(1)} ms`)
  assert.equal(p.seq, 4000)
  const full = deriveProgress(evs, 4000, { runActive: true })
  assert.equal(JSON.stringify(full.steps), JSON.stringify(p.steps))
})

// 8 · reconexión
test('cortar y restaurar la conexión no duplica ni pierde eventos; los huecos se detectan', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }), todo(plan3()), tool(), tool(), tool(), tool()]
  const idx = new ProgressIndex({ runActive: true })
  assert.deepEqual(idx.ingest(evs.slice(0, 3)), [])
  assert.deepEqual(idx.ingest(evs.slice(5)), [[4, 5]])              // llega el 6 antes que el 4 y el 5: hueco
  assert.equal(idx.contiguousSeq, 3)
  idx.ingest(evs.slice(2))                                           // reconexión: pide after=3 y se fusiona
  assert.deepEqual(idx.gaps(), []); assert.equal(idx.events.length, 6); assert.equal(idx.contiguousSeq, 6)
  assert.deepEqual(idx.events.map(e => e.seq), [1, 2, 3, 4, 5, 6])
})
test('eventos fuera de orden se reordenan por seq (no por ts)', () => {
  reset()
  const a = ev('state_change', { state: 'started' }), b = todo(plan3()), c = tool()
  a.ts = 30; b.ts = 20; c.ts = 10
  const idx = new ProgressIndex({ runActive: true }); idx.ingest([c, b, a])
  assert.deepEqual(idx.events.map(e => e.seq), [1, 2, 3])
  assert.equal(idx.seek().steps.length, 3)
})

// 9 · pasos automáticos
test('sin plan del modelo se derivan pasos deterministas', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }), ev('file_read', { path: 'a' }), ev('file_read', { path: 'b' }), ev('file_read', { path: 'c' }),
    ev('web_fetch', { url: 'https://x.com/1' }), ev('web_fetch', { url: 'https://x.com/2' }), ev('file_write', { path: 'informe.docx' }), ev('state_change', { state: 'done' })]
  const p = deriveProgress(evs, Infinity, { runActive: false })
  assert.equal(p.auto, true)
  // un paso por acción REAL, con su objetivo; sin paso «Responder» inventado
  assert.deepEqual(p.steps.map(s => s.text), ['Leer a', 'Leer b', 'Leer c', 'Abrir x.com', 'Abrir x.com', 'Escribir informe.docx'])
  assert.ok(p.steps.every(s => s.status === ST.DONE))
  const live = deriveProgress(evs.slice(0, 5), Infinity, { runActive: true })
  assert.equal(live.steps.at(-1).status, ST.RUN)
  assert.equal(live.steps.at(-1).text, 'Pensando')                       // lo «en curso» es pensar entre acciones, no la última acción ya terminada
  assert.ok(live.steps.slice(0, -1).every(s => s.status === ST.DONE))
})
test('pasos automáticos: búsqueda, memoria, herramientas sin evento propio y fallos', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }),
    ev('web_search', { query: 'precio bitcoin hoy' }),
    ev('memory_inject', { state: 'updated', title: 'tu/perfil' }),
    ev('memory_inject', { state: 'forgotten' }),
    ev('tool_call_finished', { name: 'file_read', ok: true, specific: true }),                          // ya tiene su evento: no duplica
    ev('tool_call_finished', { name: 'run_command', ok: true, specific: false, target: 'ls -la' }),
    ev('tool_call_finished', { name: 'read_file', ok: false, specific: true, target: 'x.txt' }),        // fallo real: sí se muestra
    ev('state_change', { state: 'done' })]
  const p = deriveProgress(evs, Infinity, { runActive: false })
  assert.deepEqual(p.steps.map(s => s.text), ['Buscar precio bitcoin hoy', 'Guardar en la memoria', 'Olvidar de la memoria', 'Usar run_command · ls -la', 'Usar read_file · x.txt'])
  assert.equal(p.steps.at(-1).status, ST.FAIL)
})
test('chat de una sola respuesta: sección de Progreso oculta', () => {
  reset()
  const p = deriveProgress([ev('state_change', { state: 'started' }), ev('llm_call', {}), ev('state_change', { state: 'done' })], Infinity, { runActive: false })
  assert.equal(p.visible, false)
})
test('«n de m» honesto: con plan creciente lleva «+»', () => {
  reset()
  const p = deriveProgress([ev('state_change', { state: 'started' }), todo([['A', 'done'], ['B', 'pending']])], Infinity, { runActive: true })
  assert.equal(countLabel(p), '1 / 2+')
  const q = deriveProgress([ev('state_change', { state: 'started' }), todo([['A', 'done'], ['B', 'pending']]), ev('state_change', { state: 'done' })], Infinity, { runActive: false })
  assert.equal(countLabel(q), '1 / 2')
})

// rewind
test('rewind: los eventos posteriores quedan superseded; el historial no se borra', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }), todo([['A', 'in_progress'], ['B', 'pending']]) /*2*/, ev('output_created', { path: 'o/a.md', name: 'a.md' }) /*3*/,
    todo([['A', 'done'], ['B', 'in_progress']]) /*4*/, ev('output_created', { path: 'o/b.md', name: 'b.md' }) /*5*/, ev('rewind', { to_seq: 3 }) /*6*/]
  const idx = new ProgressIndex({ runActive: false }); idx.ingest(evs)
  const p = idx.seek()
  assert.equal(byText(p, 'A').status, ST.INT)           // la ejecución sigue abierta y se cierra; pero el «hecho» del seq 4 no cuenta
  assert.deepEqual(deriveOutputs(evs).map(o => o.name), ['a.md'])
  assert.equal(idx.events.length, 6)                    // nada se borra
})
test('rewind invalida instantáneas posteriores a to_seq', () => {
  reset()
  const evs = [ev('state_change', { state: 'started' }), todo([['A', 'in_progress']])]
  for (let i = 0; i < 450; i++) evs.push(tool())
  evs.push(todo([['A', 'done']]))
  const done = evs.length
  const idx = new ProgressIndex({ runActive: true }); idx.ingest(evs); idx.seek()
  idx.ingest([ev('rewind', { to_seq: 100 })])
  const p = idx.seek()
  assert.equal(p.steps[0].status, ST.RUN)
  assert.ok(done > 450)
})

// Salidas y Usado
test('Salidas: versiones v1→v2 por ruta; Usado cuenta elementos distintos', () => {
  reset()
  const evs = [ev('output_created', { path: 'o/a.docx', name: 'a.docx', kind: 'docx', sha256: '1' }), ev('output_created', { path: 'o/a.docx', name: 'a.docx', kind: 'docx', sha256: '2' }),
    ev('file_read', { path: 'x' }), ev('file_read', { path: 'x' }), ev('file_read', { path: 'y' }),
    ev('web_fetch', { url: 'https://www.anthropic.com/a' }), ev('web_fetch', { url: 'https://anthropic.com/b' }), ev('web_fetch', { url: 'https://anthropic.com/b' }),
    ev('memory_inject', { title: 'Perfil' }), ev('skill_load', { title: 'docx' }), ev('skill_load', { title: 'docx' })]
  const o = deriveOutputs(evs); assert.equal(o.length, 1); assert.equal(o[0].version, 2)
  const u = deriveUsed(evs)
  assert.equal(u.docs.count, 2); assert.equal(u.web.count, 2); assert.equal(u.web.items[0].domain, 'anthropic.com'); assert.equal(u.web.items[0].count, 2)
  assert.equal(u.memory.count, 1); assert.equal(u.skills.items[0].uses, 2)
  assert.equal(rowSummary(u.docs, (i) => i.path), 'x +1')
})
test('Usado: con 60 elementos el menú se topa en 50 y dice cuántos faltan', () => {
  reset()
  const evs = []; for (let i = 0; i < 60; i++) evs.push(ev('file_read', { path: `f${i}` }))
  const u = deriveUsed(evs)
  assert.equal(u.docs.count, 60); assert.equal(u.docs.items.length, 50); assert.equal(u.docs.more, 10)
  assert.equal(deriveUsed([]).docs.count, 0); assert.equal(deriveUsed([ev('file_read', { path: 'a' })]).docs.count, 1)
})

// geometría
test('railPath: valores exactos para subir y bajar y caso sin recorrido', () => {
  assert.equal(railPath({ x: 100, y: 50 }, { x: 100, y: 150 }, 10), 'M 100 50 H 26 A 16 16 0 0 0 10 66 V 134 A 16 16 0 0 0 26 150 H 100')
  assert.equal(railPath({ x: 100, y: 150 }, { x: 100, y: 50 }, 10), 'M 100 150 H 26 A 16 16 0 0 1 10 134 V 66 A 16 16 0 0 1 26 50 H 100')
  assert.equal(railPath({ x: 100, y: 50 }, { x: 100, y: 50.4 }, 10), '')
  // radio acotado por la mitad de la distancia y por el hueco horizontal
  assert.match(railPath({ x: 100, y: 0 }, { x: 100, y: 10 }, 10), /A 5 5 /)
  assert.match(railPath({ x: 14, y: 0 }, { x: 14, y: 100 }, 10), /A 4 4 /)
})
test('duración del salto y plan del raíl', () => {
  assert.equal(railDuration(0), 260); assert.equal(railDuration(300), 360); assert.equal(railDuration(5000), 700)
  assert.deepEqual(railPlan({ fromIdx: 1, toIdx: 4 }), { rail: true, highlight: true })
  assert.equal(railPlan({ fromIdx: 0, toIdx: 12 }).rail, false)
  assert.equal(railPlan({ fromIdx: 0, toIdx: 2, mounted: false }).rail, false)
  assert.equal(railPlan({ fromIdx: 0, toIdx: 2, reducedMotion: true }).rail, false)
})

// accesibilidad
test('solo se anuncian cambios de paso y con límite de frecuencia', () => {
  reset()
  const a = deriveProgress([ev('state_change', { state: 'started' }), todo([['A', 'in_progress'], ['B', 'pending']])], Infinity, { runActive: true })
  const b = deriveProgress([ev('state_change', { state: 'started' }), todo([['A', 'done'], ['B', 'in_progress']])], Infinity, { runActive: true })
  assert.equal(announcement(a, a, 5000, 0), null)
  assert.deepEqual(announcement(a, b, 5000, 0), { text: 'B', kind: 'start' })
  assert.equal(announcement(a, b, 5100, 5000), null)
})
test('SNAPSHOT_EVERY es 200', () => assert.equal(SNAPSHOT_EVERY, 200))

test('buscar en el historial conserva retrocesos tardíos y deduplicados', () => {
  const events = [
    ev('state_change',{state:'started'},'r1',1),
    ev('todo_update',{steps:[{text:'Tarea antigua',status:'pending'}]},'r1',2),
    ev('rewind',{to_seq:1},'r1',3),
    ev('todo_update',{steps:[{text:'Tarea nueva',status:'pending'}]},'r1',4),
    ev('rewind',{to_seq:3},'r1',5)
  ]
  const idx = new ProgressIndex()
  idx.ingest([events[0],events[1],events[4]])
  idx.ingest([events[3],events[2],events[4]])
  for (const [seq,expected] of [[2,['Tarea antigua']],[3,[]],[4,['Tarea nueva']],[5,[]]]) {
    assert.deepEqual(idx.seek(seq).steps.map(s=>s.text),expected)
  }
})
