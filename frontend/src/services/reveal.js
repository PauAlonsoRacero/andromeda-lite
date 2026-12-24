// Lo que aparece en una respuesta (archivo creado, tabla, código, gráfico, imagen) entra con el barrido de píxeles, de uno en uno.
import { pixelWipe, still } from './pixelWipe.js'

const selector = '.md-table,.answer-code,.chart-block,.fc[data-testid="file-card"],.bubble-ai img'
const queue = []
let busy = false

async function next() {
  if (busy) return
  busy = true
  while (queue.length) {
    const { el, key } = queue.shift()
    const host = el.closest('.msg-ai')
    if (!el.isConnected || !host || still()) continue
    const { width, height, bottom, top } = el.getBoundingClientRect()
    if (!width || !height || bottom < 0 || top > innerHeight) continue
    if (height > 1600 || width > 2000 || el.querySelectorAll('tr').length > 400) {
      el.animate?.([{opacity:0},{opacity:1}], {duration:220})
      continue
    }
    await pixelWipe(el, { host, key }).catch(() => {})
  }
  busy = false
}

export function watchAnswer(host, id) {
  if (still()) return () => {}
  const seen = new Set()
  let raf
  const scan = () => {
    raf = 0
    host.querySelectorAll(selector).forEach((el,i) => {
      const key = id + ':' + (el.querySelector('.fc-main')?.title || i)
      if (seen.has(key)) return
      seen.add(key)
      if (queue.length < 8) queue.push({el,key})
    })
    next()
  }
  const observer = new MutationObserver(records => {
    if (!raf && records.some(r=>Array.from(r.addedNodes).some(n=>n.nodeType===1 &&
      (n.matches(selector) || n.querySelector(selector))))) raf=requestAnimationFrame(scan)
  })
  observer.observe(host,{childList:true,subtree:true})
  scan()
  return () => { observer.disconnect(); cancelAnimationFrame(raf) }
}

/** `place` = carpeta de la conversación: las acciones de archivo del chat no la traen. */
export function outputCards(receipts = [], actions = [], place = {}) {
  const files = new Map()
  for (const f of receipts || []) if (f?.path || f?.artifact) files.set(f.artifact ? 'a:'+f.artifact : f.path,f)
  for (const f of actions || []) {
    if (f.ok && f.action==='write' && !f.needs_approval && f.path && !files.has(f.path))
      files.set(f.path,{path:f.path,size:f.size,...place})
  }
  return [...files.values()]
}

const creators = new Set(['write_file', 'create_document', 'create_presentation', 'artifact_export'])

// Only a receipt can produce an openable card. Failures are keyed by destination
// so a successful retry removes the earlier warning without hiding other errors.
export function outputProgress(steps, active, files) {
  const done = new Set(files.map(f => f.path))
  const failures = new Map()
  for (const step of steps || []) {
    if (!creators.has(step.name)) continue
    const args = step.args || {}
    const path = args.path || args.file || args.filename || ''
    const key = path || step.name
    if (step.ok === false && !done.has(path)) failures.set(key, path || step.name)
    else failures.delete(key)
  }
  const pending = []
  for (const event of active || []) {
    if (event.kind !== 'tool' || event.state !== 'active' || !creators.has(event.name)) continue
    if (!done.has(event.target)) pending.push(event)
    failures.delete(event.target || event.name)
  }
  return { failures:[...failures.values()], pending }
}
