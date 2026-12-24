import test from 'node:test'
import assert from 'node:assert/strict'
import {groupTitle,previewStyle} from '../src/services/optionPreview.js'

test('El grupo se presenta al entrar y al reanudar una ventana virtual',()=>{
  const rows=Array.from({length:160},(_,i)=>({group:i<125?'Sans':'Serif'}))
  assert.equal(groupTitle(rows,0),'Sans')
  assert.equal(groupTitle(rows,124),'')
  assert.equal(groupTitle(rows,124,124),'Sans')
  assert.equal(groupTitle(rows,125,124),'Serif')
  assert.equal(groupTitle(rows,126,124),'')
  assert.equal(groupTitle([],0),'')
})
test('La vista previa limita el estilo a la familia tipográfica',()=>{
  assert.deepEqual(previewStyle(),{})
  assert.deepEqual(previewStyle({fontFamily:'Georgia',position:'fixed'}),{'font-family':'Georgia'})
})
