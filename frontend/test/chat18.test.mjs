import test from 'node:test'
import assert from 'node:assert/strict'
import {outputProgress} from '../src/services/reveal.js'
import {emptyRun,applyEvents} from '../src/services/agentRun.js'

test('UI-10 · dos herramientas sin id, mismo destino y resultados invertidos',()=>{
  const path='informe.pdf'
  const start=name=>({type:'tool_start',name,target:path})
  const done=(name,ok)=>({type:'tool',name,args:{path},ok})
  const status=r=>outputProgress(r.steps,r.trace,r.outputs)
  let r=applyEvents(emptyRun(),[start('write_file'),start('artifact_export')])
  assert.equal(status(r).pending.length,2)
  r=applyEvents(r,[done('artifact_export',false)])
  assert.deepEqual(status(r).pending.map(x=>x.name),['write_file'])
  r=applyEvents(r,[done('write_file',false)])
  assert.deepEqual(status(r).failures,[path])
  r=applyEvents(r,[start('write_file'),done('write_file',true),{type:'output_created',path},{type:'output_created',path}])
  assert.deepEqual(status(r),{failures:[],pending:[]})
  assert.equal(r.outputs.length,1)
})
