import test from 'node:test'
import assert from 'node:assert/strict'
globalThis.localStorage={getItem:()=> 'en',setItem(){}}
globalThis.document={documentElement:{}}
const i18n=await import('../src/stores/i18n.js')
const writes=[]
let resolve
globalThis.fetch=async (url,options)=>{
  if (!options) return new Promise(r=>{resolve=r})
  writes.push(JSON.parse(options.body))
  return {ok:true}
}
test('el perfil gana al idioma local al iniciar',async()=>{
  const ready=i18n.hydrateLangFromBackend()
  assert.equal(writes.length,0)
  resolve({ok:true,json:async()=>({value:'ca'})})
  await ready
  assert.equal(i18n.lang(),'ca')
  assert.deepEqual(writes.splice(0),[{language:'ca'},{value:'ca'}])
})
test('la lectura tardía no deshace una elección posterior',async()=>{
  const ready=i18n.hydrateLangFromBackend()
  await i18n.setLang('fr')
  resolve({ok:true,json:async()=>({value:'es'})})
  await ready
  assert.equal(i18n.lang(),'fr')
  assert.deepEqual(writes.splice(0),[{language:'fr'},{value:'fr'}])
})
test('un fallo de lectura no escribe en disco',async()=>{
  const ready=i18n.hydrateLangFromBackend()
  resolve({ok:false})
  await ready
  assert.equal(writes.length,0)
})
