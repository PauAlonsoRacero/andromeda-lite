import test from 'node:test'
import assert from 'node:assert/strict'
import { accepts, libraryType, rekey } from '../src/services/library.js'

const now = new Date(2026, 11, 20, 12)
const defaults = { types: [], status:'active', date:'', pinned:false }

test('UI-23 filtra 500 elementos por tipo, archivo y fijación sin mutar el catálogo', () => {
  const files = Array.from({length:500}, (_, i) => ({name:i+'.'+['pptx','html','png','csv'][i%4], archived:i%3===0, pinned:i%5===0}))
  const matches = files.filter(f=>accepts(libraryType(f.name),f,f.pinned,{types:['slides','data'],status:'archived',pinned:true}))
  assert.equal(matches.length,18)
  assert.equal(files.length,500)
  assert.equal(accepts('page',undefined,false,defaults),true)
  assert.equal(accepts('page',{archived:true},false,defaults),false)
})
test('UI-23 fecha de apertura local, semana desde el lunes y fechas ausentes', () => {
  function check(date, day) {
    return accepts('docs',day && {opened:+new Date(2026,11,day)},false,{...defaults,date},now)
  }
  assert.ok(check('today',20))
  assert.ok(!check('today',19))
  assert.ok(check('week',14))
  assert.ok(!check('week',13))
  assert.ok(check('month',1))
  assert.ok(!check('month'))
  assert.ok(!check('month',22))
})
test('UI-23 traslada el archivo lógico al renombrar y retira sus metadatos al eliminarlo', () => {
  const old = { a:{archived:true} }
  assert.deepEqual(rekey(old,'a','b'),{b:{archived:true}})
  assert.deepEqual(rekey(old,'a'),{})
  assert.ok(old.a.archived)
})

import { stableRows } from '../src/services/library.js'
test('UI-22 una recarga de 500 tarjetas conserva las referencias salvo el cambio real', () => {
  const first = Array.from({length:500}, (_,id)=>({id,title:'doc '+id,revision:1}))
  const refreshed = first.map(item => ({...item})).reverse()
  refreshed[15].revision++
  const result = stableRows(first,refreshed,'id')
  result.forEach((item,i)=>assert.equal(item === first[item.id], i !== 15))
})
