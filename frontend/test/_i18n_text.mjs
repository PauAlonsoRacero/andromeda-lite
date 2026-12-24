// VIS-11: los textos viven en src/i18n/<idioma>.js. Devuelve el mismo formato que el antiguo stores/i18n.js
// (cabecera + `const DICT = {` con un bloque `  es: {` … `  },` por idioma) para las pruebas que lo recorren.
import { readFileSync } from 'node:fs'

export const LANG_IDS = ['es', 'en', 'de', 'zh', 'fr', 'ca']
export function localeBody(id) {
  const s = readFileSync(new URL(`../src/i18n/${id}.js`, import.meta.url), 'utf8')
  return s.slice(s.indexOf('export default {\n') + 'export default {\n'.length, s.lastIndexOf('}'))
}
export function i18nText() {
  const cab = readFileSync(new URL('../src/stores/i18n.js', import.meta.url), 'utf8')
  return cab + '\nconst DICT = {\n' + LANG_IDS.map(id => `  ${id}: {\n${localeBody(id)}  },\n`).join('') + '}\n'
}
