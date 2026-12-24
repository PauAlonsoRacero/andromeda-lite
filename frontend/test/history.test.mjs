import test from 'node:test'
import assert from 'node:assert/strict'
import { groupHistory } from '../src/services/history.js'

const P = [{ id: 'p1', name: 'A', conversationIds: ['c3'] }, { id: 'p2', name: 'B' }]
const C = [
  { id: 'c1', title: 'x', favorite: true },
  { id: 'c2', title: 'y', projectId: 'p1' },
  { id: 'c3', title: 'z' },                 // vinculada solo por conversationIds
  { id: 'c4', title: 'w', favorite: true, projectId: 'p2' },
  { id: 'c5', title: 'v' },
]

test('fijados incluye los favoritos aunque estén en un proyecto', () => {
  assert.deepEqual(groupHistory(C, P).pinned.map(c => c.id), ['c1', 'c4'])
})
test('proyectos listan sus chats por projectId y por conversationIds', () => {
  const g = groupHistory(C, P)
  assert.deepEqual(g.projects[0].chats.map(c => c.id), ['c2', 'c3'])
  assert.deepEqual(g.projects[1].chats.map(c => c.id), ['c4'])
})
test('recientes excluye fijados y chats de proyecto', () => {
  assert.deepEqual(groupHistory(C, P).recent.map(c => c.id), ['c5'])
})
test('proyecto sin chats y respeto del límite', () => {
  const g = groupHistory([{ id: 'a' }, { id: 'b' }, { id: 'c' }], [{ id: 'q' }], { recentLimit: 2 })
  assert.equal(g.projects[0].chats.length, 0)
  assert.equal(g.recent.length, 2)
  assert.equal(g.recentTotal, 3)
})
test('projectId huérfano cae a recientes', () => {
  assert.equal(groupHistory([{ id: 'a', projectId: 'zzz' }], []).recent.length, 1)
})

import { codeThreads, cycleThread } from '../src/services/history.js'

test('las secciones no cambian de proyecto y los recientes siguen la última actividad', () => {
  const g = groupHistory([{id:'a',section:'Viajes', projectId:'p1'}, {id:'b',section:'Viajes'},
    {id:'c',createdAt:'2026-03-01'}, {id:'d',updatedAt:'2026-04-04'}],P)
  assert.deepEqual(g.sections[0].chats.map(c=>c.id),['a','b'])
  assert.deepEqual(g.projects[0].chats.map(c=>c.id),['a'])
  assert.deepEqual(g.recent.map(c=>c.id),['d','c'])
})

test('Code prioriza carpetas activas, conserva las ausentes y recorre los hilos en ambos sentidos', () => {
  const g = codeThreads([{id:1,code:{folderId:'a'}},{id:2,code:{folderId:'b'}},{id:3,code:{folderId:'b'}},{id:4}], [{id:'b',name:'Beta'}],new Set([3]))
  assert.deepEqual(g.map(x=>[x.id,x.running]),[['b',1],['a',0],['',0]])
  assert.equal(g[0].folder.name,'Beta')
  assert.equal(g[1].folder,undefined)
  const ids=g.flatMap(x=>x.chats.map(c=>c.id))
  assert.equal(cycleThread(ids,4,false),2)
  assert.equal(cycleThread(ids,2,true),4)
  assert.equal(cycleThread([],2,false),null)
})
