import test from 'node:test'
import assert from 'node:assert/strict'
import { reviewRows,reviewFilter,reviewText } from '../src/artifacts/shared/review.js'

const cases = {
  docs:[{blocks:[{type:'heading',level:3,text:'Título'}]},'H3','Título'],
  slides:[{slides:[{layout:'title',title:'Intro',notes:'Hablar'}]},'notes','Hablar'],
  sheet:[{rows:[[1,'=A1+#REF!']]},'ƒx','#REF!'],
  data:[{widgets:[{kind:'table',title:'Total',sql:'SELECT 1'},{kind:'table',title:'Otro',sql:'SELECT 1'}]},'table','SELECT 1'],
  design:[{tokens:{color:'red'},artboards:[{name:'A',kind:'svg',width:20,height:30}]},'CSS','red'],
  whiteboard:[{nodes:[{id:'a',text:'Hola'}],edges:[{from:'a',to:'b'}]},'→','Hola → ?'],
  page:[{html:'<img src="local.png">'},'img','local.png']
}
for(const [type,fixture] of Object.entries(cases)) {
  test('Revisión de '+type,()=>{
    const [content,tag,q]=fixture
    const a={type,content}
    const snapshot=JSON.stringify(a)
    const rows=reviewRows(a)
    const found=reviewFilter(rows,{q:q.toLowerCase(),tag,sort:true})
    assert.ok(found.length)
    assert.ok(reviewText(found).includes(q))
    assert.equal(JSON.stringify(a),snapshot)
    assert.ok(reviewFilter(rows,{issues:true}).every(r=>r.problem))
    if(type==='sheet') assert.equal(found[0].title,'Hoja1!B1')
    if(type==='slides') assert.match(found[0].title,/1 s/)
    if(!['slides','design'].includes(type)) assert.equal(reviewFilter(rows,{issues:true}).length,1)
  })
}
