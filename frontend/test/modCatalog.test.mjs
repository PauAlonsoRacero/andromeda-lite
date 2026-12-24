import test from 'node:test'
import assert from 'node:assert/strict'
import {modCatalog} from '../src/services/modCatalog.js'

const catalog = (overview={}, match=()=>true) => modCatalog(
  [{id:'datos',category:'work'}, {id:'documentos',category:'work',enabled:true}],
  [{id:'crear-docx'}, {id:'crear-pptx'}], [{id:'git',label:'Git'}], overview,{work:'Trabajo'},match)

test('offline overview includes local detail targets and workflow suggestions', () => {
  const view = catalog()
  assert.deepEqual(view.featured.slice(0,3).map(x=>x.modType),['plugin','skill','connector'])
  assert.deepEqual(view.categories,[{slug:'work',label:'Trabajo',count:2}])
  assert.equal(view.flows[0].modType,'proposal')
  assert.equal(view.mine[0].id,'documentos')
  assert.ok(view.recent.length)
})
test('workflow and recent cards resolve to real IDs, respecting search', () => {
  const data = {workflows:[{id:'wf-revision'}],new:[{id:'missing'},{id:'crear-docx'}]}
  assert.equal(catalog(data).flows[0].modType,'workflow')
  assert.deepEqual(catalog(data).recent.map(x=>x.id),['crear-docx'])
  assert.deepEqual(catalog(data,x=>x.name==='Git').featured.map(x=>x.id),['git'])
})
