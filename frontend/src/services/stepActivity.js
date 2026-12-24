// stepActivity.js — la actividad del agente en tres niveles: qué está pensando → lo que ha hecho, por bloques → el detalle de cada paso
// (terminal, comando, salida, imágenes). Puro, probado con node --test. Todo sale de los eventos: aquí no se inventa ningún paso.
import { groupChatSteps } from './stepgroups.js'

const IMG = /\.(png|jpe?g|webp|gif|svg)$/i
const WRITES = new Set(['write_file', 'copy', 'move', 'artifact_export'])

/** Imágenes que este paso ha creado o visto: las que declara el evento o, si escribió un archivo de imagen, ese archivo. */
export function imagesOf(s) {
  if (!s || s.ok === false) return []
  const own = Array.isArray(s.images) ? s.images : []
  const a = s.args || {}
  const written = WRITES.has(s.name) ? [a.dst || a.to || a.path] : []
  return [...new Set([...own, ...written].filter(p => typeof p === 'string' && IMG.test(p)))]
}
export const sawImages = (s) => s?.name === 'read_image'

/** URL de una imagen de la carpeta de Code o del espacio de trabajo del chat. Rutas relativas; el servidor las confina. */
export function imageUrl(path, { folderId = '', projectId = '' } = {}) {
  const q = encodeURIComponent
  if (folderId) return `/api/code/folders/${q(folderId)}/fs/raw?path=${q(path)}`
  return `/api/files/raw?path=${q(path)}${projectId ? `&project=${q(projectId)}` : ''}`
}

/** Primera línea de lo que el modelo dijo antes de usar herramientas, sin marcas: título del bloque. '' si no sirve de título. */
export function blockTitle(text) {
  const line = String(text || '').split('\n').map(l => l.trim()).find(l => l && !l.startsWith('```')) || ''
  const clean = line.replace(/^(#+|[-*]|\d+\.)\s+/, '').replace(/(\*\*|__|`)/g, '').replace(/[\s:.…]+$/, '').trim()
  return clean.length > 160 ? '' : clean
}

const FAMILY = { exec: 'run', files: 'read', docs: 'read', write: 'edit', web: 'web', memory: 'mem' }
const familyOf = (s) => (sawImages(s) || s.name === 'generate_image' ? 'img' : FAMILY[s.kind] || 'other')

/**
 * Bloques de actividad. Con texto del modelo («Pruebo la integración») el bloque es todo lo que hizo después de decirlo; sin él, los pasos
 * seguidos de la misma familia. Un paso suelto sin título no lleva bloque: sería repetirse.
 * → [{ id, title, family, steps, rows, ok, ms }]
 */
export function activityBlocks(steps) {
  const out = []
  for (const s of steps || []) {
    if (s.kind === 'plan') continue
    const title = blockTitle(s.say), family = familyOf(s), last = out[out.length - 1]
    const same = last && (title ? last.title === title : !!last.title || last.family === family)
    if (same) last.steps.push(s)
    else out.push({ id: `b-${s.step_id ?? s.id ?? s.n ?? out.length}`, title, family, steps: [s] })
  }
  return out.map(b => ({ ...b, rows: groupChatSteps(b.steps), ok: b.steps.every(s => s.ok !== false),
    families: [...new Set(b.steps.map(familyOf))], ms: b.steps.reduce((n, s) => n + (Number(s.ms) || 0), 0) }))
}

const SHELLS = { bash: 'Bash', sh: 'sh', zsh: 'zsh', fish: 'fish', pwsh: 'PowerShell', powershell: 'PowerShell', cmd: 'CMD', node: 'Node.js', npm: 'npm', npx: 'npm', pnpm: 'pnpm', yarn: 'Yarn', git: 'Git', docker: 'Docker', cargo: 'Cargo', go: 'Go', make: 'Make', ruby: 'Ruby', pytest: 'Python', pip: 'Python', uv: 'Python' }

/** Con qué se ejecutó un comando: su intérprete o programa. Andromeda lo lanza directamente, sin shell; si no se reconoce, «Terminal». */
export function terminalName(command) {
  const first = /^\s*(?:"([^"]+)"|'([^']+)'|(\S+))/.exec(String(command || ''))
  const bin = (first?.[1] || first?.[2] || first?.[3] || '').split(/[/\\]/).pop().replace(/\.(exe|cmd|bat)$/i, '').toLowerCase()
  if (/^python[\d.]*$|^py$|^pip\d*$/.test(bin)) return 'Python'
  return Object.hasOwn(SHELLS, bin) ? SHELLS[bin] : 'Terminal'
}

/** Salida de un comando sin la línea «código de salida N» que ya se enseña aparte. {code, text} */
export function commandOutput(s) {
  const m = /^(?:\[[^\]\n]*\] )?código de salida (-?\d+|None)\n?/.exec(String(s?.result || ''))
  const code = s?.exec?.exit ?? (m && m[1] !== 'None' ? Number(m[1]) : null)
  return { code, text: String(s?.result || '').slice(m ? m[0].length : 0).replace(/\s+$/, '') }
}

/** ¿Salió bien? Un comando que termina con código distinto de 0 se ejecutó, pero falló. */
export function stepOk(s) {
  if (s?.ok === false) return false
  if (s?.name !== 'run_command') return true
  const { code } = commandOutput(s)
  return !s.exec?.timeout && (code == null || code === 0)
}

const SANDBOX = { bwrap: 'bubblewrap', seatbelt: 'Seatbelt', appcontainer: 'AppContainer', jobobject: 'Job Object', unshare: 'unshare' }
export const sandboxName = (s) => s?.exec?.env || SANDBOX[s?.exec?.sandbox] || ''

/** Duración legible: 0,4 s · 12 s · 4 min 41 s · 1 h 3 min. '' si no hay medida. */
export function spell(ms, lang) {
  const v = Number(ms)
  if (!(v > 0)) return ''
  if (v < 9950) return `${(Math.max(v, 100) / 1000).toLocaleString(lang, { maximumFractionDigits: 1 })} s`
  const s = Math.round(v / 1000)
  if (s < 60) return `${s} s`
  return s < 3600 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`
}

/** Frase rotativa: índice en el instante `elapsed` (cambia cada 3,2 s y no repite la primera hasta dar la vuelta). */
export const PHRASES = 6
export const phraseAt = (elapsed, n = PHRASES) => Math.floor(Math.max(0, elapsed || 0) / 3200) % n
