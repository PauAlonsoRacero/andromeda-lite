import test from 'node:test'
import assert from 'node:assert/strict'
import { tierOf, autoUiScale, resolveUiScale, autoQuality, resolveQuality, exportScale, applyDisplay, readDisplay } from '../src/services/display.js'

test('nivel por resolución física', () => {
  assert.equal(tierOf(1920), '1080p'); assert.equal(tierOf(2200), '1080p')
  assert.equal(tierOf(2560), '2k'); assert.equal(tierOf(3000), '2k')
  assert.equal(tierOf(3840), '4k'); assert.equal(tierOf(0), '1080p')
})

test('escala automática: solo si el sistema no escala', () => {
  assert.equal(autoUiScale(1920, 1), 1)
  assert.equal(autoUiScale(2560, 1), 1.25)
  assert.equal(autoUiScale(3840, 1), 1.5)          // tope
  assert.equal(autoUiScale(3840, 2), 1)            // retina / 4K con escalado del SO
  assert.equal(autoUiScale(2560, 1.5), 1)
})

test('escala manual válida o 1', () => {
  assert.equal(resolveUiScale(1.25, 1920, 1), 1.25)
  assert.equal(resolveUiScale('x', 1920, 1), 1)
  assert.equal(resolveUiScale(5, 1920, 1), 1)
  assert.equal(resolveUiScale('auto', 3840, 1), 1.5)
})

test('calidad automática según pantalla y equipo', () => {
  assert.equal(autoQuality({ tier: '1080p', cores: 8, memoryGb: 16 }), 'high')
  assert.equal(autoQuality({ tier: '4k', cores: 12, memoryGb: 32 }), 'balanced')
  assert.equal(autoQuality({ tier: '4k', cores: 4, memoryGb: 8 }), 'low')
  assert.equal(autoQuality({ tier: '1080p', cores: 2, memoryGb: 8 }), 'low')
  assert.equal(resolveQuality('high', { tier: '4k', cores: 2 }), 'high')   // lo elegido manda
  assert.equal(resolveQuality('rara', { tier: '1080p', cores: 8, memoryGb: 16 }), 'high')
})

test('exportScale: ≥2 y ≤3', () => {
  assert.equal(exportScale(1), 2); assert.equal(exportScale(1.5), 2); assert.equal(exportScale(2), 2); assert.equal(exportScale(3.5), 3)
})

test('applyDisplay escribe atributos y zoom', () => {
  const style = {}; const set = (k, v) => { style[k] = v }; const del = (k) => { delete style[k] }
  const doc = { documentElement: { dataset: {}, style: { setProperty: set, removeProperty: del } } }
  const r = applyDisplay(doc, { tier: '4k', cssWidth: 3840, dpr: 1, cores: 12, memoryGb: 32 }, {})
  assert.deepEqual(r, { scale: 1.5, quality: 'balanced', tier: '4k' })
  assert.equal(doc.documentElement.dataset.res, '4k'); assert.equal(style.zoom, '1.5')
  applyDisplay(doc, { tier: '1080p', cssWidth: 1920, dpr: 1, cores: 8, memoryGb: 16 }, {})
  assert.equal('zoom' in style, false)
})

test('readDisplay con entorno simulado', () => {
  const d = readDisplay({ devicePixelRatio: 2, screen: { width: 1920 }, navigator: { hardwareConcurrency: 10, deviceMemory: 16 } })
  assert.equal(d.physicalWidth, 3840); assert.equal(d.tier, '4k'); assert.equal(d.cores, 10)
})
