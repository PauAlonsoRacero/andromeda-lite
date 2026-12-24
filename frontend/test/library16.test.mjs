import test from 'node:test'
import assert from 'node:assert/strict'
import { accepts, destinations, libraryType } from '../src/services/library.js'

test('UI-23 distingue los ficheros de tokens de datos genéricos',()=>{
  assert.equal(libraryType('equipo/Tema.TOKENS.JSON'),'system')
  assert.equal(libraryType('sistema/design-system.json'),'system')
  assert.equal(libraryType('informe.json'),'data')
  assert.equal(libraryType('informe.tokens.json.txt'),'docs')
  const options={status:'active',types:['system','docs']}
  assert.ok(accepts('system',null,false,options))
  assert.equal(accepts('data',null,false,options),false)
})

test('UI-23 búsqueda de destino ignora carpeta actual, dupes y espacios',()=>{
  const dirs=['tmp','tmp/','Catálogo/','Catálogo/dos/']
  assert.deepEqual(destinations(dirs,'tmp/f.txt',' CATÁLOGO ','Inicio').map(x=>x.id),['Catálogo','Catálogo/dos'])
  assert.deepEqual(destinations(dirs,'tmp/f.txt','','Inicio').map(x=>x.id),['/','Catálogo','Catálogo/dos'])
  assert.deepEqual(destinations(dirs,'f.txt','','Inicio').map(x=>x.id),['tmp','Catálogo','Catálogo/dos'])
  assert.deepEqual(destinations([], 'a.txt','','Inicio'),[])
  assert.equal(dirs[1],'tmp/')
})
