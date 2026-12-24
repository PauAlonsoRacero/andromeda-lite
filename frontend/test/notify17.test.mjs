import test from 'node:test'
import assert from 'node:assert/strict'
import { stackNotices, dismissGesture, onNotice, announceNotice } from '../src/services/notice.js'

test('Los avisos se deduplican por tipo y texto, hasta tres visibles', () => {
  const stack = ['A','B','C','D','C'].reduce((list,text)=>stackNotices(list,{text,kind:'info'}),[])
  assert.deepEqual(stack.map(item=>item.text), ['B','D','C'])
  assert.deepEqual(stackNotices(stack,{text:'C',kind:'error'}).map(item=>item.text), ['D','C','C'])
})

test('Un gesto horizontal por distancia o velocidad descarta el aviso', () => {
  assert.ok(dismissGesture(-45,0,5000))
  assert.ok(dismissGesture(22,3,200))
  assert.equal(dismissGesture(-22,30,50),false)
  assert.equal(dismissGesture(1,0,0),false)
  assert.equal(dismissGesture(44,0,5000),false)
})

test('Solo los errores se anuncian con prioridad y el desmontaje cancela la escucha', () => {
  const seen=[]
  const off=onNotice(item=>seen.push(item.level))
  for (const kind of ['success','info','error']) announceNotice({text:'ok',kind})
  off()
  announceNotice({text:'otro',kind:'info'})
  assert.deepEqual(seen,['polite','polite','assertive'])
})
