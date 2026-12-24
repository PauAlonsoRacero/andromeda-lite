// ECO-07 — selector de estilos de plugin: reglas puras (ids, aprobados, agrupación, resolución) y envío al servidor.
import test from 'node:test'
import assert from 'node:assert/strict'
import { isPluginStyle, approvedIds, groupByPlugin, resolveStyle, canApproveMore } from '../src/services/pluginstyles.js'
import { styleFields, normalizeStyle, menuItems, OUTPUT_STYLES } from '../src/services/sessionmenu.js'

const LIST = [
  { id: 'plug-a-breve', label: 'Breve', plugin: 'a', plugin_name: 'Plugin A', approved: true, chars: 40, preview: 'x' },
  { id: 'plug-a-largo', label: 'Largo', plugin: 'a', plugin_name: 'Plugin A', approved: false, chars: 90, preview: 'y' },
  { id: 'plug-b-seco', label: 'Seco', plugin: 'b', plugin_name: 'B', approved: true, chars: 10, preview: 'z' },
]

test('ids de plugin válidos, y nada que se parezca pero no lo sea', () => {
  assert.ok(isPluginStyle('plug-a-breve'))
  for (const bad of ['plug-', 'Plug-a', 'plug-A', 'concise', '', null, undefined, 'plug-a b', 'plug-' + 'a'.repeat(80)]) assert.equal(isPluginStyle(bad), false, String(bad))
})

test('solo los aprobados son elegibles y se agrupan por plugin', () => {
  assert.deepEqual([...approvedIds(LIST)].sort(), ['plug-a-breve', 'plug-b-seco'])
  assert.deepEqual(groupByPlugin(LIST).map(g => [g.plugin, g.styles.length]), [['a', 2], ['b', 1]])
  assert.deepEqual(groupByPlugin(LIST, true).map(g => [g.name, g.styles.map(s => s.id)]), [['Plugin A', ['plug-a-breve']], ['B', ['plug-b-seco']]])
  assert.deepEqual(groupByPlugin(null), [])
})

test('resolveStyle: un estilo de plugin retirado cae a normal; sin lista cargada se manda tal cual', () => {
  const ap = approvedIds(LIST)
  assert.equal(resolveStyle('plug-a-breve', ap, OUTPUT_STYLES), 'plug-a-breve')
  assert.equal(resolveStyle('plug-a-largo', ap, OUTPUT_STYLES), 'normal')
  assert.equal(resolveStyle('plug-a-largo', null, OUTPUT_STYLES), 'plug-a-largo')
  assert.equal(resolveStyle('tutor', ap, OUTPUT_STYLES), 'tutor')
  assert.equal(resolveStyle('inventado', ap, OUTPUT_STYLES), 'normal')
  assert.equal(resolveStyle('', ap, OUTPUT_STYLES), 'normal')
})

test('el estilo del chat manda sobre el global, también el de plugin', () => {
  const ap = approvedIds(LIST)
  assert.deepEqual(styleFields({ outputStyle: 'plug-a-breve' }, 'tutor', '', ap), { response_style: 'plug-a-breve', style_custom: null })
  assert.deepEqual(styleFields({}, 'plug-b-seco', '', ap), { response_style: 'plug-b-seco', style_custom: null })
  assert.equal(styleFields({ outputStyle: 'plug-a-largo' }, 'tutor', '', ap).response_style, 'normal')        // retirado: nunca llega al servidor
  assert.deepEqual(styleFields({}, 'custom', 'mi texto', ap), { response_style: 'custom', style_custom: 'mi texto' })
  assert.equal(styleFields({}, 'tutor', '').response_style, 'tutor')                                          // llamada antigua de 3 argumentos
})

test('normalizeStyle conserva ids de plugin válidos y el menú de sesión los añade tras los propios', () => {
  assert.equal(normalizeStyle('plug-a-breve'), 'plug-a-breve')
  assert.equal(normalizeStyle('plug-<script>'), 'normal')
  const sub = menuItems({}, ['plug-a-breve', 'basura']).find(i => i.id === 'style').sub
  assert.deepEqual(sub, [...OUTPUT_STYLES, 'plug-a-breve'])
  assert.deepEqual(menuItems({}).find(i => i.id === 'style').sub, OUTPUT_STYLES)
})

test('tope de aprobados', () => {
  assert.equal(canApproveMore(LIST, 3), true)
  assert.equal(canApproveMore(LIST, 2), false)
  assert.equal(canApproveMore([], undefined), true)
})
