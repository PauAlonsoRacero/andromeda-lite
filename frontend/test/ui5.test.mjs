import test from 'node:test'
import assert from 'node:assert/strict'
import {notificationGroups} from '../src/services/stepgroups.js'
import {armBoost,takeBoost} from '../src/services/powerBoost.js'
test('separa esperas, conserva incidencias y agrupa operaciones terminadas',()=>{
 const rows=notificationGroups(['fallido','hecho','hecho','en_curso','hecho'].map((status,i)=>({status,id:i,text:['a','b','a','c','c'][i],tool:'read'})))
 assert.equal(rows.length,3)
 assert.equal(rows[0].incident,true)
 assert.equal(rows[1].count,2)
 assert.equal(rows[2].status,'en_curso')
})
test('un incremento de potencia solo vale para un turno de su chat',()=>{
 armBoost({model:'demo',to_level:'high'},'a','1')
 assert.equal(takeBoost('b'),null)
 assert.equal(takeBoost('a').level,'high')
 assert.equal(takeBoost('a'),null)
})
