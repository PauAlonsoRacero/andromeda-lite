// Tiempo del reductor de eventos en una tarea larga con 400 pasos previos.
import { performance } from 'node:perf_hooks'
import assert from 'node:assert/strict'
import { emptyRun, applyEvents } from '../frontend/src/services/agentRun.js'

const base = applyEvents(emptyRun(), Array.from({length:400}, (_, i) =>
  ({id: String(i), type:'tool', name:'read_file', ok:true})), 1)
const times = []
for (let batch = 0; batch < 16; ++batch) {
  let state = base
  const start = performance.now()
  for (let i=0; i<2000; ++i) {
    state = applyEvents(state, [{type:'assistant_delta', text:'x'}], i+2)
  }
  times.push(performance.now()-start)
  assert.equal(state.live.length,2000)
  assert.equal(state.steps,base.steps)
}
const sorted = times.slice(1).sort((a,b)=>a-b)
console.log(JSON.stringify({steps:400,events:2000,first_ms:times[0],median_ms:sorted[7],p95_ms:sorted[14]}))
