import { test } from 'node:test'
import assert from 'node:assert/strict'
import { auditSource } from '../scripts/a11y-audit.mjs'

test('botón de solo icono sin nombre se detecta', () => {
  assert.equal(auditSource('<button onClick={x}><svg width="1"><path/></svg></button>').length, 1)
  assert.equal(auditSource('<button>✕</button>').length, 1)
})
test('aria-label, title o texto visible lo hacen accesible', () => {
  assert.equal(auditSource('<button aria-label="Cerrar"><svg/></button>').length, 0)
  assert.equal(auditSource('<button title="Cerrar"><svg/></button>').length, 0)
  assert.equal(auditSource("<button><svg/>{t('x')}</button>").length, 0)
  assert.equal(auditSource('<button>Guardar</button>').length, 0)
})
test('un > dentro de una expresión no corta la etiqueta', () => {
  assert.equal(auditSource('<button onClick={() => a > b && go()} aria-label="x"><svg/></button>').length, 0)
})
test('F52: el código fuente no tiene botones de solo icono sin nombre', async () => {
  const { readdirSync, readFileSync } = await import('node:fs')
  const { join } = await import('node:path')
  const walk = (d) => readdirSync(d, { withFileTypes: true }).flatMap(e => e.isDirectory() ? walk(join(d, e.name)) : e.name.endsWith('.jsx') ? [join(d, e.name)] : [])
  const malos = walk('src').flatMap(f => auditSource(readFileSync(f, 'utf8'), f))
  assert.deepEqual(malos.map(m => `${m.file}:${m.line} ${m.snippet}`), [])
})
