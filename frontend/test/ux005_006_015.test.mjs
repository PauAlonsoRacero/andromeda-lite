// UX-005 (importar skills fuera del chat), UX-006 (filas vacías y skill → Personalizar), UX-015 (selector de idioma: lógica del store).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { usedRowEmpty } from '../src/services/progress.js'

const src = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), 'utf8')

test('UX-006: una fila sin elementos está vacía aunque `count` sea >0; la web cuenta las búsquedas', () => {
  assert.equal(usedRowEmpty('skills', undefined), true)
  assert.equal(usedRowEmpty('skills', { count: 2, items: [] }), true)
  assert.equal(usedRowEmpty('skills', { count: 1, items: [{ name: 'a' }] }), false)
  assert.equal(usedRowEmpty('web', { count: 0, items: [], searches: ['q'] }), false)
  assert.equal(usedRowEmpty('web', { count: 3, items: [], searches: [] }), true)
  assert.equal(usedRowEmpty('memory', { count: 1, items: [] }), true)
})

test('UX-006: la skill usada abre Personalizar, no Memoria; el menú ya no usa `count` para habilitarse', () => {
  const s = src('components/UsedMenu.jsx')
  assert.match(s, /openSkill\(i\.name\)/)
  assert.doesNotMatch(s, /props\.id === 'skills'[^\n]*open-settings/)
  assert.match(s, /'andromeda:go-tab', \{ detail: 'customize' \}/)
  assert.match(s, /setSkillTarget\(name\)/)
  assert.match(src('components/CustomizePanel.jsx'), /const name = skillTarget\(\)/)
  assert.match(s, /usedRowEmpty\(props\.id, row\(\)\)/)
  assert.match(src('App.jsx'), /\['artifacts', 'projects', 'customize'\]\.includes\(e\.detail\)/)
})

test('UX-005: «Importar» ya no está en el chat y sigue en Personalizar → Skills y en la paleta', () => {
  const chat = src('components/Chat.jsx')
  assert.doesNotMatch(chat, /openImportWizard|home-import/)
  assert.match(src('components/CustomizePanel.jsx'), /data-testid="open-import-wizard" onClick=\{openImportWizard\}/)
  assert.match(src('components/CommandPalette.jsx'), /openImportWizard\(\)/)
})

// ── UX-015: cambio de idioma sin recarga, persistencia y sin claves crudas, en los seis idiomas ───────────────────
const almacen = new Map()
globalThis.localStorage = { getItem: (k) => (almacen.has(k) ? almacen.get(k) : null), setItem: (k, v) => almacen.set(k, String(v)) }
globalThis.document = { documentElement: {} }
const llamadas = []
globalThis.fetch = (url, opt) => { llamadas.push([url, opt && opt.method]); return Promise.resolve({ ok: true, json: async () => ({}) }) }
const i18n = await import('../src/stores/i18n.js')
const dic = async (id) => (await import(`../src/i18n/${id}.js`)).default

for (const id of ['en', 'es', 'ca', 'fr', 'de', 'zh']) {
  test(`UX-015: setLang('${id}') cambia t() al instante, persiste y marca <html lang>`, async () => {
    const d = await dic(id)
    assert.equal(await i18n.setLang(id), true)
    assert.equal(i18n.lang(), id)
    assert.equal(i18n.t('imp.open'), d['imp.open'])
    assert.notEqual(i18n.t('imp.open'), 'imp.open')                              // sin clave cruda
    assert.equal(almacen.get('andromeda_lang'), id)
    assert.equal(globalThis.document.documentElement.lang, id)
    assert.ok(llamadas.some(([u, m]) => u === '/api/settings/language' && m === 'POST'))
  })
}

test('UX-015: un idioma desconocido se ignora y no cambia nada', async () => {
  await i18n.setLang('es')
  assert.equal(await i18n.setLang('klingon'), false)
  assert.equal(i18n.lang(), 'es')
})
