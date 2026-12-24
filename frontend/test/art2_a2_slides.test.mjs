// ART2-014 — lógica pura de Slides: patrón maestro, imágenes como activos con hash, vista de orador.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { MASTERS, THEMES, masterOf, footerText, imageAssetName, opsImageRef, slideImageSrc, speakerInfo, fmtClock, assetUrl, opTheme } from '../src/artifacts/slides/slidemodel.js'

test('el patrón maestro del visor coincide con el del servidor (render.py)', () => {
  const py = fs.readFileSync(new URL('../../backend/app/docspec/pipeline/render.py', import.meta.url), 'utf8')
  const block = py.slice(py.indexOf('MASTERS = {'), py.indexOf('}\n\n\ndef resolve_master'))
  for (const [name, m] of Object.entries(MASTERS)) {
    assert.match(block, new RegExp(`"${name}": \\{"bar": "${m.bar}", "footer": ${m.footer ? 'True' : 'False'}\\}`), name)
  }
  for (const [name, th] of Object.entries(THEMES)) assert.equal(th.master, name)
})

test('opTheme lleva el patrón maestro y sin master es plain', () => {
  assert.equal(opTheme('oscuro').value.master, 'oscuro')
  assert.equal(masterOf({ primary: '#fff' }).bar, 'none')
  assert.equal(masterOf(THEMES.sobrio).bar, 'bottom')
})

test('pie del patrón: no en portada ni sección, igual que el servidor', () => {
  assert.equal(footerText('Charla', { layout: 'title' }, 1, 3, THEMES.claro), '')
  assert.equal(footerText('Charla', { layout: 'bullets' }, 2, 3, THEMES.claro), 'Charla · 2/3')
  assert.equal(footerText('Charla', { layout: 'bullets' }, 2, 3, {}), '')
})

test('imagen como activo: nombre por hash, misma imagen = mismo nombre, referencia en lugar del data URI', () => {
  const sha = 'ab'.repeat(32)
  assert.equal(imageAssetName(sha, 'image/png'), 'slide-abababababababab.png')
  assert.equal(imageAssetName(sha, 'image/svg+xml'), null)
  assert.equal(imageAssetName('zz', 'image/png'), null)
  const ops = opsImageRef({ layout: 'image', image: 'data:image/png;base64,AAA' }, 3, 'slide-x.png', sha)
  assert.deepEqual(ops[0], { op: 'add', path: '/slides/3/image_ref', value: { asset: 'slide-x.png', sha256: sha } })
  assert.deepEqual(ops[1], { op: 'remove', path: '/slides/3/image' })
  assert.equal(opsImageRef({ layout: 'image' }, 0, 'a.png', sha).length, 1)
  assert.equal(slideImageSrc({ image_ref: { asset: 'a b.png' } }, 'id1'), assetUrl('id1', 'a b.png'))
  assert.equal(slideImageSrc({ image: 'data:image/png;base64,AA' }, 'id1'), 'data:image/png;base64,AA')
})

test('vista de orador: actual, siguiente, notas y reloj', () => {
  const s = [{ title: 'a', notes: 'nota' }, { title: 'b' }]
  assert.equal(speakerInfo(s, 0).next.title, 'b')
  assert.equal(speakerInfo(s, 0).notes, 'nota')
  assert.equal(speakerInfo(s, 1).next, null)
  assert.equal(speakerInfo(s, 9).index, 1)
  assert.equal(speakerInfo([], 0).current, null)
  assert.equal(fmtClock(65_000), '01:05')
  assert.equal(fmtClock(3_661_000), '1:01:01')
  assert.equal(fmtClock(-5), '00:00')
})
