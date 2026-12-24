import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { parse } from '@babel/parser'

test('UI-45 · español visible fuera del catálogo', () => {
  const exceptions = new Set(['Andromeda', 'Claude Code', 'JSON', 'CSV'])
  const hits = []
  for (const file of fs.readdirSync('src', {recursive:true}).filter(x => x.endsWith('.jsx'))) {
    function visit(node) {
      if (!node || typeof node !== 'object') return
      const value = node.type === 'JSXText' ? node.value :
        node.type === 'JSXAttribute' && ['title','placeholder','aria-label'].includes(node.name.name)
        && node.value?.type === 'StringLiteral' ? node.value.value : ''
      if (!exceptions.has(value.trim()) && /[áéíóúñ¿¡]|\b(el|los|la|las|un|una|de|para|con|del)\b/i.test(value)) {
        hits.push([file, node.loc.start.line, value.trim()])
      }
      for (const [k,v] of Object.entries(node)) if (!['loc','extra','comments'].includes(k)) visit(v)
    }
    visit(parse(fs.readFileSync('src/'+file,'utf8'), {sourceType:'module', plugins:['jsx']}))
  }
  assert.deepEqual(hits, [])
})
