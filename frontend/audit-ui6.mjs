import fs from 'node:fs'
import postcss from 'postcss'
const urls=[...fs.readFileSync('src/index.jsx','utf8').matchAll(/import ['"](\.\/styles\/[^'"]+\.css)['"]/g)].map(m=>m[1])
const groups=new Map()
let declarations=0,important=0
for(const url of urls){
  const root=postcss.parse(fs.readFileSync('src/'+url,'utf8'))
  root.walkDecls(d=>{
    declarations++
    if(d.important) important++
    const rule=d.parent
    if(!rule.selector || rule.parent.type!=='root')return
    for(const sel of rule.selectors){
      const k=sel+' | '+d.prop
      if(!groups.has(k))groups.set(k,new Map())
      groups.get(k).set(url,d.value)
    }
  })
}
const repeated=[...groups].filter(([,v])=>v.size>1)
const different=repeated.filter(([,v])=>new Set(v.values()).size>1)
console.log({files:urls.length,declarations,important,repeated:repeated.length,different:different.length,composer:different.filter(([k])=>k.includes('.compose5')).length})
console.log(different.slice(0,8).map(([k,v])=>[k,...v.keys()]))
