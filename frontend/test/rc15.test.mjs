import { test } from 'node:test'
import assert from 'node:assert/strict'
import { outputCards } from '../src/services/reveal.js'

test('Los recibos prevalecen sobre escrituras repetidas y excluyen operaciones pendientes', () => {
  const write = {path:'a', action:'write', ok:true}
  assert.deepEqual(outputCards([{path:'a',size:1},{path:'a',size:2}], [
    write, {...write,path:'b',needs_approval:true}, {...write,path:'c',ok:false},
    {...write,path:'d',action:'read'}, {...write,path:'e',size:3}
  ]), [{path:'a',size:2},{path:'e',size:3}])
  assert.deepEqual(outputCards(null,null),[])
})
