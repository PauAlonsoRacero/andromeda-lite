import { test } from 'node:test'
import assert from 'node:assert/strict'
import { listProjects } from '../src/services/projectview.js'

test('Projects normalize accents and sort by canonical dates without mutating input', () => {
  for(const size of [0,3,200]) {
    const rows = Array.from({length:size}, (_,i)=>({id:i,name:'Árbol '+i,updated:new Date(1000+i).toISOString()}))
    const result = listProjects(rows,'arbol','recent',[])
    assert.equal(result.length,size)
    if(size) {
      assert.equal(result[0].id,size-1)
      assert.equal(rows[0].id,0)
    }
  }
})
