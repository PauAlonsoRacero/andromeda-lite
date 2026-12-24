import test from 'node:test'
import assert from 'node:assert/strict'
import { syncOnStart } from '../src/services/projectsSync.js'

test('una sincronización tardía no descarta un proyecto creado durante la descarga', async t => {
  const values = new Map()
  const changed = [{id:'nuevo',name:'Local'}]
  const key = 'andromeda_projects'
  const oldStore = globalThis.localStorage
  const oldFetch = globalThis.fetch
  t.after(() => { globalThis.fetch = oldFetch; globalThis.localStorage = oldStore })
  globalThis.localStorage = { getItem:k=>values.get(k), setItem:(k,v)=>values.set(k,v) }
  globalThis.fetch = async () => {
    values.set(key, JSON.stringify(changed))
    return { status:200, json:async()=>({projects:[]}) }
  }
  assert.deepEqual((await syncOnStart()).list,changed)
  assert.deepEqual(JSON.parse(values.get(key)),changed)
})
