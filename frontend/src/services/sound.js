/**
 * sound.js — Motor de audio v2 (SND-03). Reproduce los archivos ORIGINALES de `public/sounds/` (manifest.json, SND-01)
 * precargados como AudioBuffer y programados con `AudioBufferSourceNode.start(when)` sobre el reloj del AudioContext.
 * Ya no sintetiza con osciladores.
 *
 * Reglas (todas en `admit()`, pura y probada en node):
 *   · Niveles: off · essentials · complete. Un sonido suena si su nivel (manifiesto) cabe en el elegido.
 *   · Prioridad T1 (atención/resultado) > T2 (marca/función/confirmación) > T3 (micro/contexto); máximo 3 voces: una
 *     de prioridad mayor quita la de menor.
 *   · 120 ms mínimos entre sonidos y como mucho 3 por segundo; un mismo `op` (operación) suena una sola vez.
 *   · Ventana sin foco: solo T1 y solo si «también en segundo plano». Incógnito: nada de T3 salvo incognito_on/off.
 *   · Sin gesto previo: se guarda SOLO el último sonido de prioridad alta (T1/T2) y suena tras el primer gesto.
 *   · Silencio inmediato: `silenceAll()` para lo que esté sonando.
 * API compatible: `playSound(nombre)` acepta los nombres antiguos (open, done, newChat…) por `LEGACY`; los de acciones
 * «Nunca» del mapa (Apéndice B.3) quedan mudos. Un fallo de audio nunca rompe la interfaz: todo devuelve false.
 */
export const LEVELS = ['off', 'essentials', 'complete']
export const MIN_GAP_MS = 120
export const MAX_PER_SECOND = 3
export const MAX_VOICES = 3
const RANK = { T1: 3, T2: 2, T3: 1 }

// Nombres antiguos → id del manifiesto (null = acción «Nunca» del mapa: no suena)
export const LEGACY = {
  open: 'ready', close: 'close', done: 'task_done', error: 'error', warning: 'warning', success: 'success',
  send: 'send', copy: 'copy', delete: 'delete', newChat: 'new_item', pin: 'pin', palette: 'palette',
  panelOpen: 'panel_open', recordStart: 'record_start', recordStop: 'record_stop', notify: 'approval_needed',
  approve: null, receive: null, minimize: null, maximize: null, switchTab: null, expand: null, collapse: null,
  panelClose: null, drop: 'send', tick: 'send', toggleOn: 'success', toggleOff: null,
}

let _manifest = null                 // { sounds: [...] } (por id)
let _index = {}
let _cfg = { level: 'essentials', volume: 0.5, background: false, incognito: false }

/** Carga el manifiesto (o lo recibe ya leído, en pruebas). */
export function setManifest(m) {
  _manifest = m
  _index = Object.fromEntries((m?.sounds || []).map((s) => [s.id, s]))
}
export const soundIds = () => Object.keys(_index)
export const resolveName = (name) => (name in LEGACY ? LEGACY[name] : name)

export function configureSound(cfg) {
  _cfg = { ..._cfg, ...cfg }
  // compatibilidad: { on:false } equivale a nivel «off»
  if (cfg && cfg.on === false) _cfg.level = 'off'
  if (_cfg.level === 'off') silenceAll()
  if (_master) _master.gain.value = _gainFor(_cfg.volume)
}

/** Volumen efectivo 0..1 (silencio, volumen inválido y límites). */
export function effectiveVolume(on, volume) {
  if (!on) return 0
  const v = Number(volume)
  if (!Number.isFinite(v)) return 0
  return Math.min(1, Math.max(0, v))
}
const _gainFor = (v) => effectiveVolume(true, v) * 0.9

/**
 * Decisión pura: ¿suena `id` ahora? `state` = { last, recent: [ms], ops: Set, voices: [{id, rank, until}] }.
 * Devuelve { ok, reason, evict? } sin efectos.
 */
export function admit(meta, cfg, state, now, { op = null, focused = true } = {}) {
  if (!meta) return { ok: false, reason: 'unknown' }
  if (cfg.level === 'off' || effectiveVolume(true, cfg.volume) <= 0) return { ok: false, reason: 'off' }
  if (cfg.level === 'essentials' && meta.level !== 'essentials') return { ok: false, reason: 'level' }
  const rank = RANK[meta.tier] || 1
  if (!focused && (rank < 3 || !cfg.background)) return { ok: false, reason: 'unfocused' }
  if (cfg.incognito && rank === 1 && !String(meta.id).startsWith('incognito_')) return { ok: false, reason: 'incognito' }
  if (op && state.ops.has(op)) return { ok: false, reason: 'dedup' }
  if (state.last != null && now - state.last < MIN_GAP_MS) return { ok: false, reason: 'gap' }
  if (state.recent.filter((t) => now - t < 1000).length >= MAX_PER_SECOND) return { ok: false, reason: 'rate' }
  const vivas = state.voices.filter((v) => v.until > now)
  if (vivas.length >= MAX_VOICES) {
    const menor = vivas.reduce((a, b) => (a.rank <= b.rank ? a : b))
    if (menor.rank >= rank) return { ok: false, reason: 'voices' }
    return { ok: true, evict: menor }
  }
  return { ok: true }
}

const _state = { last: null, recent: [], ops: new Set(), voices: [] }
let _ctx = null, _master = null, _pending = null, _unlocked = false
const _buffers = {}
let _loading = null

function ctx() {
  if (_ctx) return _ctx
  const AC = typeof window !== 'undefined' && (window.AudioContext || window.webkitAudioContext)
  if (!AC) return null
  try {
    _ctx = new AC()
    _master = _ctx.createGain()
    _master.gain.value = _gainFor(_cfg.volume)
    // QA-07: varias voces a la vez (hasta MAX_VOICES) pueden sumar por encima de 0 dBFS; un limitador final evita el recorte
    if (typeof _ctx.createDynamicsCompressor === 'function') {
      const lim = _ctx.createDynamicsCompressor()
      lim.threshold.value = -3; lim.knee.value = 0; lim.ratio.value = 20; lim.attack.value = 0.003; lim.release.value = 0.1
      _master.connect(lim); lim.connect(_ctx.destination)
    } else _master.connect(_ctx.destination)
  } catch { _ctx = null }
  return _ctx
}

/** Precarga y decodifica todos los archivos del manifiesto. Idempotente; un archivo que falle se queda mudo. */
export function preloadSounds(base = '/sounds/') {
  if (_loading) return _loading
  _loading = (async () => {
    try {
      if (!_manifest) setManifest(await (await fetch(base + 'manifest.json')).json())
      const c = ctx()
      if (!c) return
      await Promise.all((_manifest.sounds || []).map(async (s) => {
        try {
          const ab = await (await fetch(base + s.file)).arrayBuffer()
          _buffers[s.id] = await new Promise((ok, ko) => { const p = c.decodeAudioData(ab, ok, ko); if (p?.then) p.then(ok, ko) })
        } catch { /* archivo ausente o no decodificable: mudo */ }
      }))
    } catch { /* sin manifiesto: todo mudo */ }
  })()
  return _loading
}

/** Para lo que esté sonando (silencio inmediato). */
export function silenceAll() {
  for (const v of _state.voices) { try { v.src?.stop?.() } catch { /* ya parado */ } }
  _state.voices = []
}

const _focused = () => (typeof document === 'undefined' ? true : document.hasFocus?.() !== false && document.visibilityState !== 'hidden')

/** Reproduce un sonido por nombre (nuevo o antiguo). `opts.op` deduplica por operación. Nunca lanza. */
export function playSound(name, opts = {}) {
  try {
    const id = resolveName(name)
    if (!id) return false
    const meta = _index[id]
    const now = typeof performance !== 'undefined' ? performance.now() : Date.now()
    // Muestra de Ajustes (SND-05): suena aunque su nivel sea «Completo» y se esté en «Esenciales», pero nunca en «off»
    const cfg = opts.preview && _cfg.level !== 'off' ? { ..._cfg, level: 'complete', incognito: false } : _cfg
    const d = admit(meta, cfg, _state, now, { op: opts.op, focused: opts.preview ? true : (opts.focused ?? _focused()) })
    if (!d.ok) return false
    const active = _unlocked || (typeof navigator !== 'undefined' && navigator.userActivation?.hasBeenActive)
    const c = ctx()
    if (!c) return false
    if (!active || c.state === 'suspended') {
      if ((RANK[meta.tier] || 1) >= 2) _pending = id                    // solo el último de prioridad alta
      c.resume?.().catch(() => {})
      return false
    }
    const buf = _buffers[id]
    if (!buf) { preloadSounds(); return false }
    if (d.evict) { try { d.evict.src?.stop?.() } catch { /* ya parado */ } ; _state.voices = _state.voices.filter((v) => v !== d.evict) }
    const src = c.createBufferSource()
    src.buffer = buf
    src.connect(_master)
    src.start(c.currentTime + 0.005)
    _state.last = now
    _state.recent = [..._state.recent.filter((t) => now - t < 1000), now]
    if (opts.op) _state.ops.add(opts.op)
    _state.voices.push({ id, rank: RANK[meta.tier] || 1, until: now + (meta.duration_ms || 300), src })
    return true
  } catch { return false }
}

/** Llamar una vez: libera el audio en el primer gesto del usuario y precarga los archivos. */
export function unlockAudioOnGesture() {
  if (typeof window === 'undefined') return
  preloadSounds()
  const go = () => {
    window.removeEventListener('pointerdown', go, true)
    window.removeEventListener('keydown', go, true)
    _unlocked = true
    const c = ctx()
    c?.resume?.().then(async () => {
      await preloadSounds()
      if (_pending) { const p = _pending; _pending = null; playSound(p) }
    }).catch(() => {})
  }
  window.addEventListener('pointerdown', go, true)
  window.addEventListener('keydown', go, true)
}

/** Muestra de un sonido desde Ajustes. */
export const previewSound = (id) => playSound(id, { preview: true })

// Solo pruebas: estado interno limpio
export function _resetForTests() { _state.last = null; _state.recent = []; _state.ops = new Set(); _state.voices = []; _pending = null }
