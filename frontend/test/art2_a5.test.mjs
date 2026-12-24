import test from 'node:test'
import assert from 'node:assert/strict'
import { artifactIdsIn, branchArtifactsRequest, remapArtifacts } from '../src/services/branches.js'
import { validarMensajePagina, pageUrl, PAGE_SANDBOX, pedirDescarga } from '../src/artifacts/page/pagemodel.js'
import { ageLabel, widgetBadge, panelWarnings } from '../src/artifacts/data/provenance.js'
import { resolveTokens, tokenValido, DEFAULT_TOKENS } from '../src/artifacts/design/designsystem.js'

test('ramas: ids de artefacto tocados, petición y remapeo', () => {
  const tail = [{ role: 'assistant', content: 'Artefacto creado: id=0123456789ab tipo=docs', metadata: { artifacts: ['aaaaaaaaaaaa', 'no-valido'] } }, { role: 'user', content: 'id=zzzz' }]
  assert.deepEqual(artifactIdsIn(tail).sort(), ['0123456789ab', 'aaaaaaaaaaaa'])
  assert.equal(branchArtifactsRequest('c1', 'm1', 1, [{ content: 'nada' }]), null)
  assert.equal(branchArtifactsRequest('', 'm1', 1, tail), null)
  const req = branchArtifactsRequest('c1', 'm1', 2, tail)
  assert.equal(req.conversation, 'c1'); assert.equal(req.index, 2); assert.equal(req.ids.length, 2)
  const nuevo = remapArtifacts([{ metadata: { artifacts: ['aaaaaaaaaaaa', 'bbbbbbbbbbbb'] } }, { content: 'x' }], { aaaaaaaaaaaa: 'cccccccccccc' })
  assert.deepEqual(nuevo[0].metadata.artifacts, ['cccccccccccc', 'bbbbbbbbbbbb']); assert.equal(nuevo[1].content, 'x')
})

test('página: solo mensajes con forma conocida y descargas declaradas', () => {
  assert.equal(PAGE_SANDBOX, 'allow-scripts')
  assert.match(pageUrl('abc', 3), /\/api\/art2\/abc\/page\?r=3/)
  for (const m of [null, 'x', [], { type: 'ready' }, { andromeda: 'design', type: 'ready' }, { andromeda: 'page', type: 'navigate', url: 'http://x' }, { andromeda: 'page', type: 'resize', height: 'x' }]) assert.equal(validarMensajePagina(m, ['a.txt']), null)
  assert.deepEqual(validarMensajePagina({ andromeda: 'page', type: 'resize', height: 1e9 }), { type: 'resize', height: 20000 })
  assert.equal(validarMensajePagina({ andromeda: 'page', type: 'download', name: 'otro.txt', text: 'x' }, ['a.txt']), null)
  assert.equal(validarMensajePagina({ andromeda: 'page', type: 'download', name: '../a.txt', text: 'x' }, ['../a.txt']), null)
  assert.equal(validarMensajePagina({ andromeda: 'page', type: 'download', name: 'a.txt', text: 5 }, ['a.txt']), null)
  assert.equal(validarMensajePagina({ andromeda: 'page', type: 'download', name: 'a.txt', text: 'x'.repeat(1_000_001) }, ['a.txt']), null)
  assert.deepEqual(validarMensajePagina({ andromeda: 'page', type: 'download', name: 'a.txt', text: 'ok' }, ['a.txt']), { type: 'download', name: 'a.txt', text: 'ok' })
})

test('página: la descarga pasa por el servidor', async () => {
  let visto
  const blob = await pedirDescarga('abc', 'a.txt', 'hola', async (u, o) => { visto = [u, o]; return { ok: true, blob: async () => 'B' } })
  assert.equal(blob, 'B'); assert.equal(visto[0], '/api/art2/abc/page/download'); assert.equal(JSON.parse(visto[1].body).name, 'a.txt')
  await assert.rejects(pedirDescarga('abc', 'a.txt', 'x', async () => ({ ok: false, status: 403 })))
})

test('datos: antigüedad y estado visibles', () => {
  assert.equal(ageLabel(null), 'sin actualizar'); assert.equal(ageLabel(10), 'hace instantes'); assert.equal(ageLabel(300), 'hace 5 min'); assert.equal(ageLabel(7200), 'hace 2 h'); assert.equal(ageLabel(3 * 86400), 'hace 3 d')
  const b = widgetBadge({ id: 'w', state: 'stale', age_seconds: 200000, query: 'SELECT 1', source: 'datos.csv', source_kind: 'file' })
  assert.equal(b.warn, true); assert.equal(b.age, 'hace 2 d'); assert.equal(b.source, 'archivo: datos.csv')
  assert.equal(widgetBadge({ state: 'raro' }).state, 'never'); assert.equal(widgetBadge({ id: 'x', state: 'ok', age_seconds: 5 }).warn, false)
  assert.equal(panelWarnings({ widgets: [{ state: 'ok' }, { state: 'error' }, { state: 'never' }] }), 2)
})

test('diseño: precedencia petición > sistema > defecto', () => {
  assert.deepEqual(resolveTokens(null, null), DEFAULT_TOKENS)
  const t = resolveTokens({ '--primary': '#f00' }, { tokens: { '--primary': '#0f0', '--accent': '#00f' } })
  assert.equal(t['--primary'], '#f00'); assert.equal(t['--accent'], '#00f'); assert.equal(t['--background'], '#ffffff')
  assert.equal(tokenValido('--x', 'url(http://e)'), false); assert.equal(tokenValido('x', '#fff'), false); assert.equal(tokenValido('--x', '#fff'), true)
})
