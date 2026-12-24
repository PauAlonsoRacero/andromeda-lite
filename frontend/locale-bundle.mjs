// Compilación únicamente. El editor, las pruebas y Vite dev siguen leyendo los
// diccionarios originales. En producción compartimos las claves entre idiomas.
const separator = '\u001f'

export function packLocale(dict) {
  const keys = Object.keys(dict).sort()
  const groups = new Map()
  for (const key of keys) {
    const dot = key.indexOf('.')
    if (dot < 1 || key.includes(separator) || typeof dict[key] !== 'string' || dict[key].includes(separator))
      throw new Error('Clave o traducción incompatible con el diccionario compacto: ' + key)
    const prefix = key.slice(0, dot)
    if (!groups.has(prefix)) groups.set(prefix, [])
    groups.get(prefix).push(key.slice(dot+1))
  }
  const names = [...groups].map(([prefix, suffixes]) => [prefix, suffixes.join(separator)])
  const ordered = [...groups].flatMap(([prefix, suffixes]) => suffixes.map(s => prefix+'.'+s))
  return { names, values: ordered.map(k => dict[k]).join(separator) }
}

export function unpackLocale(names, packed) {
  const values = packed.split('\u001f')
  const dict = {}
  let index = 0
  for (const [prefix, suffixes] of names) {
    for (const suffix of suffixes.split('\u001f')) dict[prefix+'.'+suffix] = values[index++]
  }
  if (index !== values.length) throw new Error('Incomplete locale')
  return dict
}

export function localeBundle() {
  const shared = 'virtual:andromeda-locale-keys'
  let keys
  return {
    name: 'andromeda-locale-bundle',
    apply: 'build',
    buildStart() { keys = undefined },
    resolveId(id) { if (id === shared) return '\0'+shared },
    load(id) {
      if (id === '\0'+shared) return 'const keys='+keys+';export default packed=>('+unpackLocale.toString()+')(keys,packed)'
    },
    transform(code, id) {
      if (!/\/src\/i18n\/(es|en|de|ca|fr|zh)\.js$/.test(id)) return
      const body = this.parse(code).body
      const obj = body[0]?.declaration
      if (body.length !== 1 || obj?.type !== 'ObjectExpression') this.error('Expected a static locale object')
      const dict = Object.fromEntries(obj.properties.map(p => {
        if (p.computed || p.key?.type !== 'Literal' || p.value?.type !== 'Literal') this.error('Expected static locale entries')
        return [p.key.value,p.value.value]
      }))
      const { names, values } = packLocale(dict)
      const current = JSON.stringify(names)
      if (keys && keys !== current) this.error('Locale key mismatch')
      keys = current
      return 'import unpack from "'+shared+'";export default unpack('+JSON.stringify(values)+')'
    },
  }
}
