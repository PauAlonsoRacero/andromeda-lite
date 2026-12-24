import {test} from 'node:test'
import assert from 'node:assert/strict'
import {usedFromMessages} from '../src/services/sessionSummary.js'
import {alreadyBoosted, armBoost, takeBoost} from '../src/services/powerBoost.js'
test('lecturas de tres archivos y una edición son dos herramientas',()=>{
  const steps=['read_file','read_file','read_file','edit_file'].map((name,i)=>({name,kind:i===3?'write':'files',args:{path:String(i)}}))
  assert.equal(usedFromMessages([{metadata:{agent_steps:steps}}]).find(row=>row.kind==='tools').count,2)
})
test('la potencia se consume una vez sin repetir la misma propuesta',()=>{
  const s={model:'example',to_level:'high'}
  armBoost(s,'a',5)
  assert.equal(takeBoost('a').level,'high')
  assert.equal(takeBoost('a'),null)
  assert.ok(alreadyBoosted('a',s))
  assert.ok(!alreadyBoosted('b',s))
  assert.ok(!alreadyBoosted('a',{...s,to_level:'ultra'}))
})
