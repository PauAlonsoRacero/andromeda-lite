// F67 — genera src/fonts.css con SOLO los subconjuntos latin y latin-ext en woff2 (es/ca/en).
// Fontsource trae cirílico, griego, vietnamita… y cada uno en woff y woff2: 2,8 MB de los 4 MB de `dist`.
// Uso: node scripts/gen-fonts.mjs   (tras cambiar las familias/pesos de abajo o actualizar @fontsource/*)
import { readFileSync, writeFileSync, existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const FAMILIAS = {
  inter: [400, 500, 600, 700],
  'playfair-display': [500, 600, 700],
  'inter-tight': [400, 500, 600, 700, 800],
  'jetbrains-mono': [400, 500],
}
const SUBSETS = ['latin', 'latin-ext']

const out = ['/* GENERADO por scripts/gen-fonts.mjs — no editar a mano. Sólo latin + latin-ext, woff2. */']
for (const [fam, pesos] of Object.entries(FAMILIAS)) {
  for (const w of pesos) {
    for (const sub of SUBSETS) {
      const f = path.join(root, 'node_modules', '@fontsource', fam, `${sub}-${w}.css`)
      if (!existsSync(f)) { console.error('falta', f); process.exit(1) }
      let css = readFileSync(f, 'utf8')
      css = css.replace(/,\s*url\([^)]*\.woff\)\s*format\('woff'\)/g, '')        // quita el respaldo woff
      css = css.replace(/url\(\.\/files\/([^)]+)\)/g, `url(../node_modules/@fontsource/${fam}/files/$1)`)
      out.push(css.trim())
    }
  }
}
writeFileSync(path.join(root, 'src', 'fonts.css'), out.join('\n') + '\n')
console.log('src/fonts.css escrito')
