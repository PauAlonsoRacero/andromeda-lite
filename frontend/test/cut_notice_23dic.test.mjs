import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
const src = (p) => readFileSync(new URL('../src/' + p, import.meta.url), 'utf8')

test('una respuesta cortada por el límite muestra un aviso, y los errores a medias siguen avisando', () => {
  const c = src('components/CutNotice.jsx')
  assert.match(c, /usage\?\.truncated &&/)
  assert.match(c, /partial_error/)
  assert.match(src('components/MessageBubble.jsx'), /<CutNotice meta=\{meta\(\)\} \/>/)
})

test('el aviso está en los seis idiomas', () => {
  for (const l of ['es', 'en', 'fr', 'de', 'ca', 'zh']) for (const k of ['act\\.cut_length', 'act\\.cut_loop', 'gen\\.temp_auto']) assert.match(src(`i18n/${l}.js`), new RegExp(`'${k}': ".+"`), `${l} ${k}`)
})
