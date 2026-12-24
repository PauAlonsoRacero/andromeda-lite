import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { filtrar, NEEDS } from '../src/services/guide.js'

const tasks = JSON.parse(readFileSync(new URL('../src/services/guidetasks.json', import.meta.url), 'utf8')).tasks
const textos = {
  'guide2.doc_md_t': 'Crear un documento', 'guide2.doc_md_d': 'Guarda un archivo', 'guide2.doc_md_l': 'Revisa el resultado', 'guide2.doc_md_p': 'Escribe una guía',
  'guide2.web_t': 'Buscar en la web', 'guide2.web_d': 'Consulta internet', 'guide2.web_l': 'Sale de tu equipo', 'guide2.web_p': 'Busca novedades',
}
const tr = (k) => textos[k] || ''

test('hay al menos 10 tareas y todas declaran lo que necesitan', () => {
  assert.ok(tasks.length >= 10)
  for (const k of tasks) assert.ok(NEEDS.includes(k.needs), k.id)
})

test('filtrar: sin texto devuelve todo; ignora mayúsculas y acentos; exige todas las palabras', () => {
  assert.equal(filtrar(tasks, '', tr).length, tasks.length)
  assert.deepEqual(filtrar(tasks, 'GUÍA', tr).map(k => k.id), ['doc_md'])
  assert.deepEqual(filtrar(tasks, 'internet equipo', tr).map(k => k.id), ['web'])
  assert.deepEqual(filtrar(tasks, 'internet documento', tr), [])
})
