import {test} from 'node:test'
import assert from 'node:assert/strict'
import {outputProgress} from '../src/services/reveal.js'
import {makeIncremental} from '../src/services/incremental.js'
import {emptyRun,applyEvents} from '../src/services/agentRun.js'
import {commitSetting} from '../src/services/settingsCommit.js'

test('El texto cerrado conserva su identidad al crecer, al seleccionar y al corregir la cola',()=>{
  let selected=false
  const calls=[]
  const render=makeIncremental(s=>{calls.push(s);return s},{hold:()=>selected})
  const first=render('uno\n\nparcial').blocks[0]
  selected=true
  assert.ok(render('uno\n\ndos\n\nfin').held)
  selected=false
  const result=render('uno\n\ndos\n\nfin')
  assert.equal(first,result.blocks[0])
  assert.deepEqual(calls,['uno\n\n','dos\n\n'])
  assert.equal(render('uno\n\ndos\n\notro').blocks,result.blocks)
  assert.equal(render('cambio\n\nfinal').html,'cambio\n\n')
})

test('Un bloque sin cerrar no entra en el renderizador de Markdown',()=>{
  const render=makeIncremental(s=>s)
  assert.equal(render('Intro\n\n```js\na\n\nb').blocks.length,1)
  assert.equal(render('Intro\n\n```js\na\n\nb\n```\n\n').blocks.length,2)
})

test('Dos exportaciones fuera de orden, fallo, reintento y recibo real',()=>{
  const start=target=>({type:'tool_start',name:'artifact_export',target})
  const done=(path,ok)=>({type:'tool',name:'artifact_export',args:{path},ok})
  const status=r=>outputProgress(r.steps,r.trace,r.outputs)
  let r=applyEvents(emptyRun(),[start('a.pdf'),start('b.pdf')])
  assert.equal(status(r).pending.length,2)
  r=applyEvents(r,[done('a.pdf',false)])
  assert.deepEqual(status(r).failures,['a.pdf'])
  assert.equal(status(r).pending[0].target,'b.pdf')
  r=applyEvents(r,[start('a.pdf'),{type:'output_created',path:'b.pdf'}])
  assert.equal(status(r).pending.length,1)
  assert.deepEqual(status(r).failures,[])
  r=applyEvents(r,[done('b.pdf',true),done('a.pdf',true)])
  assert.deepEqual(status(r),{failures:[],pending:[]})
})

test('Solo se muestra el momento de activación confirmado por el servidor',async()=>{
  const change={key:'permissions.mode',value:'manual'}
  const request=async()=>({ok:true,json:async()=>({...change,saved:true,activation:'next_check'})})
  assert.equal((await commitSetting(change,request,true)).activation,'next_check')
  assert.equal(await commitSetting({...change,value:'never'},request,true),false)
})
