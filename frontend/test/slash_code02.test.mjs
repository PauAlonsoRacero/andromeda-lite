import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { matchCommands, actionOf, mentionAt, applyMention, helpText } from '../src/services/slash.js'

const CMDS = [
  { name: 'review', aliases: ['revisa'], kind: 'prompt', source: 'builtin', description: 'Revisa' },
  { name: 'clear', aliases: ['limpiar'], kind: 'action', source: 'builtin', description: 'Nueva' },
  { name: 'help', aliases: ['ayuda'], kind: 'action', source: 'builtin', description: 'Ayuda' },
  { name: 'refactor-pro', aliases: [], kind: 'skill', source: 'skill', description: 'Skill' },
  { name: 'refactor', aliases: ['refactoriza'], kind: 'prompt', source: 'builtin', description: 'Refactor' },
]

test('matchCommands: prefijo por nombre o alias, integrados antes que skills, solo una palabra', () => {
  assert.deepEqual(matchCommands(CMDS, '/re').map(c => c.name), ['refactor', 'review', 'refactor-pro'])
  assert.deepEqual(matchCommands(CMDS, '/revi').map(c => c.name), ['review'])
  assert.deepEqual(matchCommands(CMDS, '/limp').map(c => c.name), ['clear'])        // por alias
  assert.deepEqual(matchCommands(CMDS, '/review algo'), [])                          // ya hay argumentos: la lista se cierra
  assert.deepEqual(matchCommands(CMDS, 'review'), [])
  assert.equal(matchCommands(CMDS, '/').length, 5)
  assert.equal(matchCommands(CMDS, '/', 2).length, 2)
})

test('actionOf: solo acciones y solo si el texto es exactamente el comando', () => {
  assert.equal(actionOf('/clear', CMDS).name, 'clear')
  assert.equal(actionOf('  /ayuda  ', CMDS).name, 'help')
  assert.equal(actionOf('/clear ahora', CMDS), null)
  assert.equal(actionOf('/review', CMDS), null)               // los prompt sin argumentos NO son acción
  assert.equal(actionOf('hola /clear', CMDS), null)
  assert.equal(actionOf('', CMDS), null)
})

test('mentionAt / applyMention: token junto al cursor, rutas con barra, espacios entre comillas', () => {
  assert.deepEqual(mentionAt('mira @src/ap', 12), { start: 5, query: 'src/ap' })
  assert.equal(mentionAt('correo a@b.com', 14), null)            // una @ pegada a texto no es mención
  assert.equal(mentionAt('hola', 4), null)
  assert.deepEqual(mentionAt('@', 1), { start: 0, query: '' })
  assert.deepEqual(applyMention('mira @src/ap y más', 12, 'src/app.py'), { value: 'mira @src/app.py  y más', caret: 17 })
  assert.equal(applyMention('@a', 2, 'mi carpeta/x.md').value, '@"mi carpeta/x.md" ')
  assert.deepEqual(applyMention('sin token', 3, 'x'), { value: 'sin token', caret: 3 })
})

test('helpText lista cada comando con alias y origen', () => {
  const h = helpText(CMDS, { skillLabel: 'skill', aliasLabel: 'alias' })
  assert.equal(h.split('\n').length, CMDS.length)
  assert.match(h, /\/review \(alias: \/revisa\) — Revisa/)
  assert.match(h, /\/refactor-pro \[skill\]/)
})

test('compositor: lista accesible, acciones locales y menciones solo en Code', () => {
  const s = readFileSync(new URL('../src/components/Chat.jsx', import.meta.url), 'utf8')
  for (const c of ['data-composer="true"', 'aria-activedescendant', 'role="listbox"', 'role="option"', 'aria-selected', "'/api/commands/catalog'", 'runSlashAction']) assert.ok(s.includes(c), c)
  const textarea = s.match(/<textarea[^>]*data-composer="true"[\s\S]*?\/>/)?.[0]
  assert.ok(textarea)
  assert.doesNotMatch(textarea, /role="combobox"|aria-expanded/)
  assert.match(textarea, /aria-controls=.*cmp-list/)
  assert.match(s, /codeView \? codeCfg\(\)\.folderId : null/)                        // @ solo con carpeta de Code
  assert.match(s, /actionOf\(prompt, allCmds\(\)\)[\s\S]{0,500}runSlashAction/)          // la acción se ejecuta antes de enviar nada
})
