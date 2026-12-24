import test from 'node:test'
import assert from 'node:assert/strict'
import { menuNext } from '../src/services/menuKeys.js'
const labels=['Exportar','Datos','Editar']
test('Recorrido circular, inicio y fin',()=>{
  assert.equal(menuNext(labels,2,'ArrowDown'),0)
  assert.equal(menuNext(labels,0,'ArrowUp'),2)
  assert.equal(menuNext(labels,1,'End'),2)
  assert.equal(menuNext(labels,1,'Home'),0)
  assert.equal(menuNext([],0,'ArrowDown'),-1)
})
test('Búsqueda cíclica sin activación automática',()=>{
  assert.equal(menuNext(labels,0,'e'),2)
  assert.equal(menuNext(labels,2,'E'),0)
  assert.equal(menuNext(labels,0,'x'),-1)
  assert.equal(menuNext(labels,0,' '),-1)
})
