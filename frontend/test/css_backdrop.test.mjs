// Regresión: lightningcss (el minificador de Vite) dejaba SOLO `-webkit-backdrop-filter` si el origen declaraba
// `backdrop-filter` seguido de la versión prefijada. En Chrome/Edge/WebView2 no había difuminado en ningún cristal.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { createRequire } from 'node:module'
const require = createRequire(import.meta.url)
const { transform } = require('lightningcss')
const dir = path.join(import.meta.dirname, '../src/styles')
const files = fs.readdirSync(dir).filter(f => f.endsWith('.css'))

test('ningún CSS declara -webkit-backdrop-filter a mano (lo añade el compilador)', () => {
  for (const f of files) assert.ok(!/-webkit-backdrop-filter/.test(fs.readFileSync(path.join(dir, f), 'utf8')), f)
})

test('tras compilar, cada regla con backdrop-filter conserva la versión estándar', () => {
  const targets = { chrome: 105 << 16, safari: (15 << 16) | (4 << 8), firefox: 115 << 16 }
  let total = 0
  for (const f of files) {
    const out = transform({ filename: f, code: fs.readFileSync(path.join(dir, f)), minify: true, targets }).code.toString()
    for (const m of out.matchAll(/\{[^{}]*backdrop-filter[^{}]*\}/g)) {
      total++
      assert.ok(/(^|[;{])backdrop-filter:/.test(m[0]), `${f}: sin backdrop-filter estándar → ${m[0].slice(0, 90)}`)
    }
  }
  assert.ok(total > 30, `se esperaban >30 reglas con cristal, hay ${total}`)
})
