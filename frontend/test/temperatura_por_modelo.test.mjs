// 23-dic: sin elegir temperatura manda la de cada modelo, y el chat no inventa un tope de tokens.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const src = (f) => readFileSync(new URL(`../src/${f}`, import.meta.url), 'utf8')

test('la temperatura nace sin valor y se puede volver a la del modelo', () => {
  assert.match(src('stores/settings.js'), /persisted\('andromeda_temperature', null\)/)
  assert.match(src('components/TemperatureSetting.jsx'), /setTemperature\(null\)/)
  assert.match(src('components/SettingsPanel.jsx'), /<TemperatureSetting \/>/)
})

test('el chat no manda valores fijos', () => {
  const sse = src('services/sse.js')
  assert.match(sse, /temperature = chosenTemperature\(\)/)
  assert.match(sse, /maxTokens = null/)
  assert.doesNotMatch(sse, /8192|temperature = 0\.7/)
})
