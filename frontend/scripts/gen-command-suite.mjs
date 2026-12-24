// PMN-031: genera/ejecuta la suite de conflictos desde el registro de comandos real. Uso: node scripts/gen-command-suite.mjs [--json]
// Sale con código 1 si algún caso falla (una regresión de atajos bloquea la entrega).
import { registry } from '../src/services/commands.js'
import { buildSuite, runSuite, suiteMarkdown } from '../src/services/cmdsuite.js'

const results = runSuite(registry, buildSuite(registry))
console.log(process.argv.includes('--json') ? JSON.stringify(results, null, 2) : suiteMarkdown(results))
process.exit(results.some((r) => !r.ok) ? 1 : 0)
