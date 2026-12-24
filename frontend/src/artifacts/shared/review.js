import { sheetsOf, colName } from '../sheet/sheetgrid.js'

const text = v => typeof v === 'string' ? v : Array.isArray(v) ? v.map(text).join(' · ') : String(v?.text ?? v ?? '')
const words = s => s.trim().split(/\s+/).filter(Boolean).length
export function reviewRows({type,content:c}) {
  const rows = []
  function add(tag, title, body, problem=false) {
    rows.push({tag, title:String(title||''), body:String(body??''), problem})
  }
  if(type==='docs') {
    let level=0
    for(const b of c.blocks||[]) {
      const h=b.type==='heading'
      const body=text(b.text || b.items || b.rows || b.caption || b.alt || '')
      const jump=h && b.level>level+1
      if(h) level=b.level||1
      add(h?'H'+level:b.type, (h?'#'.repeat(Math.min(6,level))+' ':'')+body.slice(0,60),
        body, !body.trim() || jump)
    }
  } else if(type==='slides') {
    for(const [i,s] of (c.slides||[]).entries()) {
      const body=[s.subtitle,s.text,...(s.bullets||[])].filter(Boolean).map(text).join('\n')
      add(s.layout, (i+1)+' · '+(s.title||s.heading||''),body,!(s.title||s.heading)||words(body)>65)
      add('notes',String(i+1)+' · '+Math.ceil(words(s.notes||'')*60/130)+' s',s.notes,!s.notes?.trim())
    }
  } else if(type==='sheet') {
    for(const sheet of sheetsOf(c)) {
      for(const [r,row] of sheet.rows.entries()) {
        for(const [i,v] of row.entries()) {
          if(v==null || v==='') continue
          const value=String(v)
          add(value.startsWith('=')?'ƒx':typeof v==='number'?'123':'Aa',sheet.name+'!'+colName(i)+(r+1),value,/#(REF!|DIV\/0!|VALUE!|N\/A)/i.test(value))
        }
      }
    }
  } else if(type==='data') {
    const seen=new Set()
    for(const w of c.widgets||[]) {
      const q=(w.sql||'').trim()
      add(w.kind,w.title,q,!q||!w.title||seen.has(q)); seen.add(q)
    }
  } else if(type==='design') {
    for(const [k,v] of Object.entries(c.tokens||{})) add('CSS',k,k+': '+v+';',!String(v).trim())
    for(const b of c.artboards||[]) add(b.kind,b.name,b.width+' × '+b.height+' px\n'+(b.source||''),!b.name||!(b.width>0&&b.height>0))
  } else if(type==='whiteboard') {
    const labels=new Map((c.nodes||[]).map(n=>[n.id,n.text||n.id]))
    const linked=new Set()
    for(const e of c.edges||[]) {
      linked.add(e.from);linked.add(e.to)
      add('→',e.label||'→',(labels.get(e.from)||'?')+' → '+(labels.get(e.to)||'?'),!labels.has(e.from)||!labels.has(e.to))
    }
    for(const n of c.nodes||[]) add(n.kind,n.id,n.text,!linked.has(n.id)||!n.text?.trim())
  } else if(type==='page') {
    const html=c.html||''
    for(const [i,line] of html.split(/\n|(?=<h[1-6]\b)/i).entries()) {
      if(!line.trim()) continue
      const tag=line.match(/<([\w-]+)/)?.[1]||'Aa'
      add(tag,String(i+1),line,/<img\b(?![^>]*\balt\s*=)/i.test(line))
    }
  }
  return rows
}

export function reviewFilter(rows,{q='',tag='',issues=false,sort=false}) {
  const term=q.trim().toLocaleLowerCase()
  const matches=rows.filter(r=>(!issues||r.problem)&&(!tag||r.tag===tag)&&(!term||(r.title+' '+r.body).toLocaleLowerCase().includes(term)))
  return sort?matches.sort((a,b)=>a.title.localeCompare(b.title,undefined,{numeric:true})):matches
}

export function reviewText(rows) {
  return rows.map(r=>[r.tag+' · '+r.title,r.body].join('\n')).join('\n\n')
}
