import test from 'node:test'
import assert from 'node:assert/strict'
import { sendFromEnv, envMessages } from '../src/artifacts/shared/cochatRuntime.js'
import { requestChange, reduceRun, resultLines, exportOnly, IDLE } from '../src/artifacts/shared/generate.js'
import { isEmpty } from '../src/artifacts/shared/empty.js'
import { agentRun } from '../src/stores/agent.js'
import { exactGroups, groupChatSteps } from '../src/services/stepgroups.js'

/** Respuesta en streaming del servidor, troceada donde peor viene. */
const sse = (events, size = 7) => {
  const bytes = new TextEncoder().encode(events.map(e => `data: ${JSON.stringify(e)}\n\n`).join(''))
  return { ok:true, status:200, body:new ReadableStream({ start(c) { for (let i=0; i<bytes.length; i+=size) c.enqueue(bytes.slice(i,i+size)); c.close() } }) }
}

test('lo que se pide en un entorno va a generar sobre ESE artefacto, nunca al agente general, y no se mezcla con otro', async () => {
  const asked = []
  const mock = data => ({ok:true, status:200, json:async () => data})
  globalThis.fetch = async (url, opts) => {
    if (url === '/api/models/active') return mock({models:['nube/grande','m']})
    if (/^\/api\/art2\/\w+\/generate$/.test(url)) {
      asked.push({id:url.split('/')[3], ...JSON.parse(opts.body)})
      return sse([{type:'phase',phase:'reading',attempt:1,mode:'edit'},{type:'delta',n:12},{type:'done',changed:true,mode:'edit',revision:2,counts:{slides:4},notes:[]}])
    }
    if (url.startsWith('/api/art/')) return mock({id:url.split('/').pop(), revision:2})
    throw Error(url)                                                    // /api/agent/jobs incluido
  }
  const main = agentRun()
  for (const id of ['A','B','A']) {
    const result = await sendFromEnv({id,type:'slides',title:'Prueba',revision:1},'cambia '+id)
    assert.equal(result.status,'done')
    assert.equal(result.result.changed,true)
  }
  assert.equal(agentRun(),main)
  assert.equal(envMessages('A').length,4)
  assert.equal(envMessages('B').length,2)
  assert.deepEqual(asked.map(j => j.id),['A','B','A'])
  assert.deepEqual(asked.map(j => j.history),[[],[],['cambia A']])
  assert.equal(asked[0].model,undefined)                                // lo decide el servidor: «nube/grande» no se elige sola
  assert.equal(asked[0].rename,false)
})

test('eventos: tildes partidas entre trozos, corte sin final y error del servidor', async () => {
  const seen = []
  const ok = await requestChange('a',{ask:'x'},{onEvent:e=>seen.push(e.type),fetchFn:async()=>sse([{type:'text',text:'añadió ñandú'},{type:'done',changed:false,text:'añadió ñandú'}],1)})
  assert.equal(ok.text,'añadió ñandú'); assert.deepEqual(seen,['text','done'])
  assert.equal((await requestChange('a',{},{fetchFn:async()=>sse([{type:'phase',phase:'writing'}])})).type,'error')
  assert.deepEqual(await requestChange('a',{},{fetchFn:async()=>({ok:false,status:429,json:async()=>({detail:'espera'})})}),{type:'error',code:'rate',detail:'espera'})
})

test('progreso y resumen del resultado; exportar no llama al modelo, crear sí', () => {
  let s = reduceRun(IDLE,{type:'phase',phase:'writing',attempt:2,mode:'create'}); s = reduceRun(s,{type:'delta',n:340})
  assert.deepEqual([s.status,s.phase,s.attempt,s.chars],['running','writing',2,340])
  const tr = (k,v) => k+(v?.n||'')
  assert.deepEqual(resultLines({type:'done',changed:true,mode:'create',counts:{widgets:3},notes:[{code:'sample_data'}]},tr),['gen.done_create · gen.n_widgets3','gen.note_sample_data'])
  assert.deepEqual(resultLines({type:'error',code:'no_result',detail:'faltaba la tabla'},tr),['gen.err_no_result','faltaba la tabla'])
  assert.ok(exportOnly('Expórtalo a PDF')); assert.ok(exportOnly('descarga el pptx'))
  assert.ok(!exportOnly('Crea un informe sobre exportaciones')); assert.ok(!exportOnly('Añade una columna y exporta'))
})

test('un artefacto está vacío hasta que tiene algo de verdad, y las 28 muestras tienen nombre en los seis idiomas', async () => {
  assert.ok(isEmpty('docs',{blocks:[{type:'paragraph',text:' '}]})); assert.ok(!isEmpty('docs',{blocks:[{type:'table',rows:[]}]}))
  assert.ok(isEmpty('sheet',{columns:2,rows:[['','']]})); assert.ok(!isEmpty('sheet',{sheets:[{rows:[[0]]}]}))
  assert.ok(isEmpty('slides',{slides:[]})); assert.ok(isEmpty('design',{artboards:[]})); assert.ok(isEmpty('page',{html:''})); assert.ok(isEmpty('whiteboard',{nodes:[]})); assert.ok(isEmpty('data',{source:'a.csv',widgets:[]}))
  for (const l of ['es','en','ca','de','fr','zh']) {
    const d = (await import(`../src/i18n/art2/${l}.js`)).default
    assert.equal(Object.keys(d).filter(k => k.startsWith('sample.') && d[k]).length,28,l)
  }
})

test('dos comandos idénticos consecutivos se agrupan y siete acciones distintas siguen visibles', () => {
  const cmds = ['a','a','b','a','c','d','e','f']
  assert.equal(groupChatSteps(cmds.map(command => ({name:'run_command',args:{command}}))).length,7)
  assert.equal(exactGroups(cmds.map((command,id) => ({id, text:'Ejecutar', actionKey:command}))).length,7)
})
