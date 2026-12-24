// progress.js — Fase 4: panel de Progreso / Salidas / Usado DERIVADO del registro de eventos (funciones puras, sin DOM).
//
// Contrato (maestro 1.2 §4.6): un reducer idempotente por `seq`; identidad estable de pasos; matriz de transiciones; ningún paso
// «en curso» tras cerrar una ejecución; pasos automáticos si el modelo no hace plan; dos marcadores (vivo / seleccionado);
// `cutSeq` para derivar Salidas y Usado «al terminar el paso p»; rewind que solo añade (los eventos posteriores quedan superseded).
// Los umbrales (similitud 0.6, instantánea cada 200 eventos) son hipótesis NO calibradas con listas reales de modelos.

export const SNAPSHOT_EVERY = 200
export const SIM_THRESHOLD = 0.6        // emparejar un paso renombrado: parecido mínimo (conservador)
export const SIM_SAME_POS = 0.4         // …si además está en la misma posición

export const ST = { PEND: 'pendiente', RUN: 'en_curso', DONE: 'hecho', FAIL: 'fallido', SKIP: 'omitido', INT: 'interrumpido',
  // Fase 9.2: WAIT y NORESP son DERIVADOS en finalize (nunca los escribe el reducer); CAN lo escribe el cierre de una cancelación
  WAIT: 'esperando', NORESP: 'sin_respuesta', CAN: 'cancelado' }
/** Estados de los que un paso ya no sale por sí solo (9.2.3). */
export const TERMINAL = new Set([ST.DONE, ST.FAIL, ST.SKIP, ST.INT, ST.CAN])
export const HEARTBEAT_S = 60       // 9.2.4: segundos sin eventos para pasar a «sin respuesta» (propuesta del maestro, configurable)
export const VISIBLE_CAP = 200      // 9.2.7: tope de pasos montados; el registro completo queda en `all`
const MAP = { pending: ST.PEND, in_progress: ST.RUN, done: ST.DONE, failed: ST.FAIL, skipped: ST.SKIP }
const CLOSED = new Set([ST.DONE, ST.FAIL, ST.SKIP, ST.INT, ST.CAN])
// matriz permitida: from → [to]
export const ALLOWED = {
  [ST.PEND]: [ST.PEND, ST.RUN, ST.DONE, ST.SKIP],     // pendiente→hecho: muchos modelos no marcan «en curso»; se acepta
  [ST.RUN]: [ST.RUN, ST.DONE, ST.FAIL, ST.SKIP, ST.INT],
  [ST.FAIL]: [ST.FAIL, ST.RUN],                        // reintento: mismo step_id, attempt+1
  [ST.INT]: [ST.INT, ST.RUN, ST.DONE],                 // reanudar
  [ST.DONE]: [ST.DONE],                                // hecho→en_curso solo con step_reopened
  [ST.SKIP]: [ST.SKIP],
  [ST.CAN]: [ST.CAN],
}
const WORK = new Set(['tool_call_finished', 'file_read', 'file_write', 'web_search', 'web_fetch', 'memory_inject', 'skill_load', 'skill_run', 'output_created'])
const SKIP_ACTIVITY_TOOLS = new Set(['update_plan'])

export function normText(s) {
  return String(s || '').toLowerCase().normalize('NFC').replace(/[^\p{L}\p{N}\s]/gu, ' ').replace(/\s+/g, ' ').trim()
}
function bigrams(s) { const o = new Map(); for (let i = 0; i < s.length - 1; i++) { const g = s.slice(i, i + 2); o.set(g, (o.get(g) || 0) + 1) } return o }
export function similarity(a, b) {
  a = normText(a); b = normText(b)
  if (a === b) return 1
  if (a.length < 2 || b.length < 2) return 0
  const A = bigrams(a), B = bigrams(b)
  let inter = 0
  for (const [g, n] of A) inter += Math.min(n, B.get(g) || 0)
  return (2 * inter) / (a.length - 1 + b.length - 1)
}

export function emptyState() {
  return { seq: 0, lastTs: 0, steps: [], history: [], anomalies: [], nextId: 1, runs: {}, lastRun: null, activity: 0, hasPlan: false, autoSrc: [], approvals: [] }
}

// ── identidad de pasos ────────────────────────────────────────────────────────
export function matchSteps(old, incoming) {
  // old: pasos vivos del estado; incoming: [{text,status}] → [{oldIdx|null}] por cada incoming
  const used = new Set(), res = new Array(incoming.length).fill(null)
  const nt = incoming.map(i => normText(i.text))
  nt.forEach((t, i) => { const j = old.findIndex((o, k) => !used.has(k) && normText(o.text) === t); if (j >= 0) { used.add(j); res[i] = j } })
  const cand = []
  incoming.forEach((inc, i) => { if (res[i] !== null) return
    old.forEach((o, j) => { if (used.has(j)) return
      const sim = similarity(o.text, inc.text)
      if (sim >= SIM_THRESHOLD || (i === j && sim >= SIM_SAME_POS)) cand.push({ i, j, sim, d: Math.abs(i - j) })
    })
  })
  cand.sort((a, b) => b.sim - a.sim || a.d - b.d || a.i - b.i)
  for (const c of cand) if (res[c.i] === null && !used.has(c.j)) { res[c.i] = c.j; used.add(c.j) }
  return { res, unmatchedOld: old.map((_, k) => k).filter(k => !used.has(k)) }
}

function anomaly(st, kind, extra) { st.anomalies.push({ kind, seq: st.curSeq, ...extra }) }

function applyTodo(st, steps, seq) {
  const incoming = (steps || []).filter(s => s && (s.text || typeof s === 'string')).map(s => (typeof s === 'string' ? { text: s, status: 'pending' } : s))
  st.hasPlan = true
  const { res, unmatchedOld } = matchSteps(st.steps, incoming)
  const next = incoming.map((inc, i) => {
    const want = MAP[inc.status] || ST.PEND
    const j = res[i]
    if (j === null) {
      return { id: `s${st.nextId++}`, text: String(inc.text), status: want === ST.RUN || want === ST.DONE ? want : ST.PEND, attempt: want === ST.PEND ? 0 : 1,
               firstSeq: seq, startSeq: want === ST.RUN || want === ST.DONE ? seq : null, closeSeq: want === ST.DONE ? seq : null,
               act0: st.activity, sinActividad: false, discarded: false }
    }
    const o = { ...st.steps[j], text: String(inc.text) }
    if (want !== o.status) {
      if (ALLOWED[o.status]?.includes(want)) {
        if (want === ST.RUN) { o.attempt = o.status === ST.PEND ? 1 : (o.attempt || 0) + 1; o.startSeq = seq; o.act0 = st.activity; o.closeSeq = null }
        if (want === ST.DONE && o.startSeq === null) { o.startSeq = seq; o.act0 = st.activity }
        if (CLOSED.has(want)) o.closeSeq = seq
        o.status = want
      } else {
        st.curSeq = seq
        anomaly(st, 'bad_transition', { stepId: o.id, from: o.status, to: want })
      }
    }
    return o
  })
  // un solo paso en curso: el de menor índice
  const runs = next.map((s, i) => (s.status === ST.RUN ? i : -1)).filter(i => i >= 0)
  if (runs.length > 1) {
    st.curSeq = seq
    anomaly(st, 'multiple_in_progress', { stepIds: runs.map(i => next[i].id) })
    for (const i of runs.slice(1)) next[i] = { ...next[i], status: ST.PEND, startSeq: null }
  }
  for (const k of unmatchedOld) st.history.push({ ...st.steps[k], discarded: true, superseded: true, supersededSeq: seq, status: st.steps[k].status === ST.RUN ? ST.INT : st.steps[k].status })
  // distintivo «sin actividad registrada»
  for (const s of next) s.sinActividad = s.status === ST.DONE && s.startSeq !== null && (st.activity - (s.act0 ?? 0)) <= 0
  st.steps = next
}

function closeRun(st, runId, how, seq) {
  // cierra pasos en curso al terminar la ejecución. Lo que iba en vuelo queda `interrumpido` (nunca `hecho`, 9.2.5);
  // al cancelar, lo pendiente pasa a `cancelado`.
  const done = how === 'done'
  if (st.runs[runId] === 'cancelling') how = 'cancel'          // un `done`/`stopped` tardío tras pedir cancelar sigue siendo cancelación
  st.steps = st.steps.map(s => {
    if (s.status === ST.RUN) return { ...s, status: how === 'error' ? ST.FAIL : ST.INT, closeSeq: seq }
    if (s.status === ST.PEND && how === 'cancel') return { ...s, status: ST.CAN, closeSeq: seq }
    if (s.status === ST.PEND && done) return { ...s, status: ST.SKIP, closeSeq: seq }
    return s
  })
  st.runs[runId] = how === 'cancel' ? 'cancel' : how
}

// ── reducer ───────────────────────────────────────────────────────────────────
export function reduce(st, e) {
  if (e.seq <= st.seq) return st                       // idempotente por seq
  st.seq = e.seq
  st.curSeq = e.seq
  const p = e.payload || {}
  const t = e.type
  if (typeof e.ts === 'number' && e.ts > 0) st.lastTs = e.ts
  if (e.run_id && !(e.run_id in st.runs)) st.runs[e.run_id] = 'open'
  if (e.run_id) st.lastRun = e.run_id
  if (t === 'todo_update') applyTodo(st, p.steps, e.seq)
  else if (t === 'step_reopened') {
    const s = st.steps.find(x => x.id === p.step_id)
    if (s && s.status === ST.DONE) { s.status = ST.RUN; s.attempt = (s.attempt || 0) + 1; s.closeSeq = null; s.startSeq = e.seq; s.act0 = st.activity }
  } else if (t === 'state_change') {
    const s = p.state
    if (s === 'started' || s === 'resumed') { if (e.run_id) st.runs[e.run_id] = 'open' }
    else if (s === 'cancelling') { if (e.run_id && st.runs[e.run_id] === 'open') st.runs[e.run_id] = 'cancelling' }
    else if (s === 'cancelled' && e.run_id) { st.runs[e.run_id] = 'cancelling'; closeRun(st, e.run_id, 'cancel', e.seq) }
    else if (['done', 'stopped', 'error', 'discarded', 'context_overflow'].includes(s) && e.run_id) closeRun(st, e.run_id, s === 'error' ? 'error' : s === 'done' ? 'done' : 'int', e.seq)
  } else if (t === 'approval') {
    if (p.decision) st.approvals = st.approvals.filter(a => a.id !== p.id)
    else if (!st.approvals.some(a => a.id === p.id)) st.approvals.push({ id: p.id, name: p.name, seq: e.seq })
  }
  if (WORK.has(t) && !(t === 'tool_call_finished' && SKIP_ACTIVITY_TOOLS.has(p.name))) {
    st.activity += 1
    st.autoSrc.push({ seq: e.seq, type: t, p: autoMeta(t, p) })
    if (st.autoSrc.length > 5000) st.autoSrc.shift()
  }
  return st
}
// HAR-A12: el backend da el paso (step_id, label_key, phase, plan_item, group_key); la interfaz no los inventa.
function autoMeta(t, p) { return { path: p.path, dst: p.dst, url: p.url, query: p.query, name: p.name, title: p.title, kind: p.kind, state: p.state, target: p.target, specific: p.specific, ok: p.ok,
  step_id: p.step_id, label_key: p.label_key, phase: p.phase, plan_item: p.plan_item ?? null, group_key: p.group_key } }

// ── rewind / superseded ───────────────────────────────────────────────────────
export function rewinds(events, upTo = Infinity) {
  return events.filter(e => e.type === 'rewind' && e.seq <= upTo).map(e => ({ at: e.seq, to: e.payload?.to_seq ?? 0 }))
}
export function isSuperseded(seq, rws) { return rws.some(r => seq > r.to && seq < r.at) }
export function liveEvents(events, upTo = Infinity) {
  const rws = rewinds(events, upTo)
  return events.filter(e => e.seq <= upTo && e.type !== 'rewind' && !isSuperseded(e.seq, rws))
}

// ── índice con instantáneas ───────────────────────────────────────────────────
const clone = (o) => JSON.parse(JSON.stringify(o))
export class ProgressIndex {
  constructor(opts = {}) { this.events = []; this._rewinds = []; this.snaps = [{ seq: 0, state: emptyState() }]; this.opts = opts; this._bySeq = new Set() }
  /** Fusiona eventos de forma idempotente y ordenada por seq. Devuelve los huecos detectados [[desde,hasta]]. */
  ingest(evs) {
    let needSort = false
    for (const e of evs || []) {
      if (!e || typeof e.seq !== 'number' || this._bySeq.has(e.seq)) continue
      if (this.events.length && e.seq < this.events[this.events.length - 1].seq) needSort = true
      if (e.type === "rewind") this._rewinds.push(e)
      this.events.push(e); this._bySeq.add(e.seq)
    }
    if (needSort) { this._rewinds.sort((a,b) => a.seq - b.seq); this.events.sort((a, b) => a.seq - b.seq); this.snaps = [this.snaps[0]] }       // llegada fuera de orden: se recalculan
    return this.gaps()
  }
  gaps() {
    const out = []; let prev = 0
    for (const e of this.events) { if (e.seq > prev + 1) out.push([prev + 1, e.seq - 1]); prev = e.seq }
    return out
  }
  get lastSeq() { return this.events.length ? this.events[this.events.length - 1].seq : 0 }
  /** Último seq sin huecos antes (para pedir `after=`). */
  get contiguousSeq() { let prev = 0; for (const e of this.events) { if (e.seq !== prev + 1) break; prev = e.seq } return prev }
  _validSnap(upTo, rws) {
    for (let i = this.snaps.length - 1; i >= 0; i--) {
      const s = this.snaps[i]
      if (s.seq > upTo) continue
      if (rws.every(r => s.seq <= r.to || s.seq >= r.at)) return s
    }
    return this.snaps[0]
  }
  /** Estado de progreso en `upTo` (por defecto el último). Reproduce desde la instantánea más cercana (O(≈200)). */
  seek(upTo = Infinity) {
    const rws = rewinds(this._rewinds, upTo)
    const snap = this._validSnap(upTo, rws)
    const st = clone(snap.state)
    let n = 0
    // posición de arranque por búsqueda binaria
    let lo = 0, hi = this.events.length
    while (lo < hi) { const m = (lo + hi) >> 1; if (this.events[m].seq <= snap.seq) lo = m + 1; else hi = m }
    for (let i = lo; i < this.events.length; i++) {
      const e = this.events[i]
      if (e.seq > upTo) break
      if (e.type === 'rewind' || isSuperseded(e.seq, rws)) { st.seq = e.seq; continue }
      reduce(st, e)
      n++
      if (st.seq - (this.snaps[this.snaps.length - 1].seq) >= SNAPSHOT_EVERY && rws.length === 0 && upTo === Infinity) {
        this.snaps.push({ seq: st.seq, state: clone(st) })
      }
    }
    return finalize(st, this.opts)
  }
}

/** Atajo puro: deriveProgress(events, upToSeq, opts). */
export function deriveProgress(events, upTo = Infinity, opts = {}) {
  const idx = new ProgressIndex(opts); idx.ingest(events); return idx.seek(upTo)
}

// ── pasos automáticos y cierre ────────────────────────────────────────────────
// Etiquetas: verbo + objetivo REAL de cada acción («Leer index.html», «Buscar: precio bitcoin»). Sin objetivo se usa el nombre genérico.
const DEFAULT_LABELS = { read: 'Leer archivos', web: 'Buscar en la web', write: 'Escribir', memory: 'Consultar memoria', skill: 'Usar skill', output: 'Crear', other: 'Trabajar',
  v_read: 'Leer', v_search: 'Buscar', v_open: 'Abrir', v_write: 'Escribir', v_output: 'Crear', v_memory: 'Consultar la memoria', v_memw: 'Guardar en la memoria',
  v_memf: 'Olvidar de la memoria', v_skill: 'Usar skill', v_tool: 'Usar', think: 'Pensando' }
const base = (x) => String(x || '').split('/').pop()
const host = (u) => { try { return new URL(u).hostname.replace(/^www\./, '') } catch { return String(u || '').slice(0, 60) } }

/** Un paso por acción real del agente, en el orden en que ocurrió. Solo se funden repeticiones idénticas consecutivas. */
function describe(s, L) {
  const p = s.p || {}
  const w = (verb, target, generic, href, file) => ({ text: target ? `${verb} ${target}` : generic, status: ST.DONE, href: href || null, file: file || null })
  switch (s.type) {
    case 'file_read': return w(L.v_read, base(p.path), L.read)
    case 'web_search': return w(L.v_search, String(p.query || '').slice(0, 70), L.web, p.query ? `https://duckduckgo.com/?q=${encodeURIComponent(String(p.query).trim())}` : null)
    case 'web_fetch': return w(L.v_open, host(p.url), L.web, /^https?:\/\//i.test(String(p.url || '')) ? p.url : null)
    case 'file_write': return w(L.v_write, base(p.path || p.dst), L.write, null, p.path || p.dst)
    case 'output_created': return w(L.v_output, base(p.path || p.name), L.output, null, p.path || p.name)
    case 'memory_inject':
      if (p.state === 'updated') return { text: L.v_memw, status: ST.DONE }
      if (p.state === 'forgotten') return { text: L.v_memf, status: ST.DONE }
      return { text: L.v_memory, status: ST.DONE }
    case 'skill_load': case 'skill_run': return w(L.v_skill, p.title || p.name, L.skill)
    case 'tool_call_finished': return { text: `${L.v_tool} ${p.name}${p.target ? ` · ${String(p.target).slice(0, 60)}` : ''}`, status: p.ok === false ? ST.FAIL : ST.DONE }
    default: return null
  }
}

export function autoSteps(src, { runActive, closed, labels = {} }) {
  const L = { ...DEFAULT_LABELS, ...labels }
  const groups = []
  const seen = new Set()
  for (const s of src) {
    if (s.type === 'tool_call_finished' && s.p.specific === true && s.p.ok !== false) continue      // la herramienta ya generó su evento específico
    const sid = s.p.step_id
    if (sid && seen.has(sid)) continue          // HAR-A12: un paso del backend = una fila (el evento específico y el genérico son el mismo)
    const d = describe(s, L)
    if (!d) continue
    if (sid) seen.add(sid)
    const p = s.p
    const target = p.path || p.dst || p.query || p.url
    const actionKey = target && s.type !== 'tool_call_finished'
      ? JSON.stringify([s.type, p.path, p.dst, p.query, p.url, p.phase, p.plan_item, d.status]) : ''
    const last = groups[groups.length - 1]
    if (last && actionKey && last.actionKey === actionKey && last.text === d.text && last.status === d.status) { last.n++; if (sid) last.stepIds.push(sid); continue }
    groups.push({ ...d, actionKey, n: 1, first: s.seq, stepIds: sid ? [sid] : [], planItem: s.p.plan_item ?? null })
  }
  const steps = groups.map(g => ({
    id: g.stepIds.length === 1 ? g.stepIds[0] : `a${g.first}`, auto: true, actionKey: g.actionKey, firstSeq: g.first, closeSeq: null, attempt: 1, discarded: false, sinActividad: false,
    text: g.n > 1 ? `${g.text} (${g.n})` : g.text, status: g.status, startSeq: g.first, href: g.href || null, file: g.file || null,
    stepIds: g.stepIds, planItem: g.planItem,
  }))
  if (steps.length) {
    const last = steps[steps.length - 1]
    if (runActive) {            // entre acciones el modelo está pensando o escribiendo: eso es lo que se muestra en curso (no se marca en curso una acción ya terminada)
      steps.push({ id: 'a-live', auto: true, firstSeq: src[src.length - 1].seq + 1, closeSeq: null, attempt: 1, discarded: false, sinActividad: false, text: L.think, status: ST.RUN, startSeq: src[src.length - 1].seq + 1 })
    } else if (closed === 'int' || closed === 'cancel') { if (last.status === ST.DONE) last.status = ST.INT }
    else if (closed === 'error') { if (last.status === ST.DONE) last.status = ST.FAIL }
  }
  return steps
}

function finalize(st, opts) {
  const runActive = !!opts.runActive
  // cierre de ejecuciones sin estado final: las anteriores a la última siempre; la última si no está activa (arranque tras kill -9)
  const order = Object.keys(st.runs)
  for (const r of order) {
    if (st.runs[r] !== 'open' && st.runs[r] !== 'cancelling') continue
    if (r !== st.lastRun || !runActive) closeRun(st, r, st.runs[r] === 'cancelling' ? 'cancel' : 'int', st.seq)
  }
  const out = { ...st, runActive }
  if (!st.hasPlan) {
    const open = Object.values(st.runs).some(v => v === 'open' || v === 'cancelling')
    const lastClosed = st.runs[st.lastRun]
    out.steps = autoSteps(st.autoSrc, { runActive: runActive && open, closed: lastClosed === 'open' || lastClosed === 'cancelling' ? null : lastClosed, labels: opts.labels })
    out.auto = true
  } else {
    out.auto = false
    out.actions = autoSteps(st.autoSrc, { runActive: false, labels: opts.labels })
  }
  // closeSeq de pasos automáticos: el inicio del siguiente - 1
  if (out.auto) out.steps.forEach((s, i) => { s.closeSeq = i < out.steps.length - 1 ? out.steps[i + 1].firstSeq - 1 : null })
  // ── 9.2: estados derivados (esperando / sin respuesta), identidad de total, fin de ejecución, tope visible ──
  const openApprovals = out.approvals || []
  const runOpen = Object.values(out.runs).some(v => v === 'open' || v === 'cancelling')
  const cancelling = Object.values(out.runs).some(v => v === 'cancelling')
  const hb = opts.heartbeatS ?? HEARTBEAT_S
  const silent = !!(runActive && runOpen && opts.now && st.lastTs && (opts.now / 1000 - st.lastTs) > hb && openApprovals.length === 0)
  out.steps = out.steps.map(s => {
    if (s.status !== ST.RUN) return s
    if (openApprovals.length) return { ...s, status: ST.WAIT }                 // espera una decisión tuya: no cuenta como «en curso»
    if (silent) return { ...s, status: ST.NORESP }                              // 9.2.4: no gira para siempre ni se da por hecho
    return s
  })
  out.unresponsive = silent
  out.cancelling = cancelling && runActive
  out.superseded = (st.history || []).map(h => ({ id: h.id, text: h.text, status: h.status, seq: h.supersededSeq ?? h.firstSeq }))
  const by = (x) => out.steps.filter(s => s.status === x).length
  // 9.2.2: los contadores se DERIVAN de los pasos; `total` es la suma de los estados (nunca se incrementa a mano)
  out.byStatus = { pendiente: by(ST.PEND), en_curso: by(ST.RUN), esperando: by(ST.WAIT), sin_respuesta: by(ST.NORESP), hecho: by(ST.DONE),
    fallido: by(ST.FAIL), omitido: by(ST.SKIP), interrumpido: by(ST.INT), cancelado: by(ST.CAN) }
  out.stepCount = out.steps.length
  out.counts = { done: out.byStatus.hecho, total: Object.values(out.byStatus).reduce((a, b) => a + b, 0) }
  // 9.2.3: fin de ejecución
  const nonTerminal = out.steps.some(s => !TERMINAL.has(s.status))
  const lastState = st.runs[st.lastRun]
  if (runActive && runOpen) out.finish = cancelling ? 'cancelling' : 'running'
  else if (!out.steps.length) out.finish = null
  else if (lastState === 'cancel') out.finish = 'cancelled'
  else if (nonTerminal || lastState === 'int') out.finish = 'interrupted'
  else if (lastState === 'error' || by(ST.FAIL) > 0) out.finish = by(ST.DONE) > 0 && lastState === 'done' ? 'completed_with_issues' : 'failed'
  else out.finish = 'completed'
  // 9.2.7: lista visible acotada alrededor del paso vivo; el recuento sigue contando todo
  out.all = out.steps
  const cap = opts.visibleCap ?? VISIBLE_CAP
  if (out.steps.length > cap) {
    const li = Math.max(0, out.steps.findIndex(s => s.status === ST.RUN || s.status === ST.WAIT || s.status === ST.NORESP))
    const start = Math.min(Math.max(0, li - Math.floor(cap / 2)), out.steps.length - cap)
    out.steps = out.steps.slice(start, start + cap)
    out.hiddenBefore = start; out.hiddenAfter = out.all.length - start - cap
  } else { out.hiddenBefore = 0; out.hiddenAfter = 0 }
  const live = out.steps.find(s => s.status === ST.RUN || s.status === ST.WAIT || s.status === ST.NORESP)
  out.liveId = live ? live.id : null
  out.lastId = out.steps.length ? out.steps[out.steps.length - 1].id : null
  out.stepCount = out.all.length
  out.growing = runActive            // «3 de 7+» mientras el plan pueda crecer
  out.visible = out.all.length > 0 // una sola respuesta sin pasos: se oculta la sección
  // 9.2.6: las esperas salen del REGISTRO, así que sobreviven a cerrar y reabrir; `stale` = la ejecución ya no está viva
  out.pendingApprovals = openApprovals.map(a => ({ ...a, stale: !(runActive && runOpen) }))
  out.needsYou = openApprovals.length > 0 && runOpen && runActive
  return out
}

/** Etiqueta honesta «n de m» («3 de 7+» si el plan puede crecer). */
export function countLabel(p) { return p.counts.total ? `${p.counts.done} / ${p.counts.total}${p.growing ? '+' : ''}` : '' }

/** seq que cerró el paso (último cierre); en curso o sin cierre = último evento recibido. */
export function cutSeq(step, progress) {
  if (!step) return progress.seq
  if (step.status === ST.RUN || step.closeSeq == null) return progress.seq
  return step.closeSeq
}

// ── dos marcadores ────────────────────────────────────────────────────────────
export function initialNav() { return { sel: null, follow: true, baseSeq: 0 } }
export function navSelect(nav, id, progress) {
  const live = progress.liveId || progress.lastId
  if (id === live) return { sel: null, follow: true, baseSeq: progress.seq }
  return { sel: id, follow: false, baseSeq: progress.seq }
}
export function navBackToLive(nav, progress) { return { sel: null, follow: true, baseSeq: progress.seq } }
export function navView(nav, progress, eventsAfter = 0) {
  const live = progress.liveId || progress.lastId
  const selected = nav.follow || !progress.steps.some(s => s.id === nav.sel) ? live : nav.sel
  const readOnly = !!selected && selected !== live
  return {
    selectedId: selected, liveId: progress.liveId, readOnly,
    newCount: nav.follow ? 0 : eventsAfter,
    backLabel: progress.runActive ? 'live' : 'end',
    showBack: !nav.follow && readOnly,
  }
}
/** Cuántos eventos de trabajo llegaron desde que el usuario navegó (para «N pasos nuevos»). */
export function workSince(events, baseSeq) { return events.filter(e => e.seq > baseSeq && e.type === 'tool_call_finished' && e.payload?.name !== 'update_plan').length }

// ── Salidas y Usado ───────────────────────────────────────────────────────────
export function deriveOutputs(events, upTo = Infinity) {
  const by = new Map()
  for (const e of liveEvents(events, upTo)) {
    if (e.type !== 'output_created') continue
    const p = e.payload || {}
    const k = p.path || p.name
    if (!k) continue
    const cur = by.get(k) || { path: p.path, name: p.name || String(p.path).split('/').pop(), kind: p.kind, versions: [] }
    cur.versions.push({ seq: e.seq, sha256: p.sha256 || null, size: p.size ?? null })
    cur.size = p.size ?? cur.size
    by.set(k, cur)
  }
  return [...by.values()].map(o => ({ ...o, version: o.versions.length }))
}
const domainOf = (u) => { try { return new URL(u).hostname.replace(/^www\./, '') } catch { return String(u || '').split('/')[0] } }
export function deriveUsed(events, upTo = Infinity, cap = 50) {
  const files = new Map(), web = new Map(), memory = new Map(), skills = new Map(), searches = new Set(), folders = new Map()
  for (const e of liveEvents(events, upTo)) {
    const p = e.payload || {}
    if ((e.type === 'file_read' || e.type === 'file_write') && (p.path || p.dst)) {
      const fp = String(p.dst || p.path), cut = fp.lastIndexOf('/'), dir = cut > 0 ? fp.slice(0, cut) : '/'
      const g = folders.get(dir) || { dir, name: dir.split('/').filter(Boolean).pop() || '/', files: new Map() }
      const f = g.files.get(fp) || { path: fp, name: fp.slice(cut + 1), read: false, written: false }
      if (e.type === 'file_read') f.read = true; else f.written = true
      g.files.set(fp, f); folders.set(dir, g)
    }
    if (e.type === 'file_read' && p.path) files.set(p.path, { path: p.path, seq: e.seq })
    else if (e.type === 'web_fetch' && p.url) { const d = domainOf(p.url); const g = web.get(d) || { domain: d, urls: new Set() }; g.urls.add(p.url); web.set(d, g) }
    else if (e.type === 'web_search' && p.query) searches.add(p.query)
    else if (e.type === 'memory_inject') {
      const k = p.id || p.title || p.path || p.name
      if (!k) continue
      const was = memory.get(k)
      const state = ['updated', 'forgotten'].includes(p.state) ? p.state : was?.state || 'read'
      // Solo identificador de evento y acción. No copiar texto ni consultas al historial.
      const op = ({ memory_write:'write', memory_edit:'edit', memory_forget:'forget', memory_search:'search', memory_read:'read' })[p.name]
      const action = typeof op === 'string' ? op : p.state === 'forgotten' ? 'forget' : p.state === 'updated' ? 'edit' : 'read'
      const history = [...(was?.history || []).slice(-49), { seq:e.seq, action }]
      memory.set(k, { key:k, title:p.title || was?.title || String(k), state, history, total:(was?.total || 0) + 1 })
    }
    else if (e.type === 'skill_load' || e.type === 'skill_run') { const k = p.title || p.name; if (k) { const s = skills.get(k) || { name: k, uses: 0 }; s.uses++; skills.set(k, s) } }
  }
  const webGroups = [...web.values()].map(g => ({ domain: g.domain, count: g.urls.size, urls: [...g.urls] })).sort((a, b) => b.count - a.count)
  const rows = {
    docs: { items: [...files.values()], count: files.size },
    web: { items: webGroups.slice(0, cap), count: [...web.values()].reduce((n, g) => n + g.urls.size, 0), domains: webGroups.length, searches: [...searches], more: Math.max(0, webGroups.length - cap) },
    memory: { items: [...memory.values()].slice(0, cap), count: memory.size, more: Math.max(0, memory.size - cap) },
    skills: { items: [...skills.values()].slice(0, cap), count: skills.size, more: Math.max(0, skills.size - cap) },
    folders: foldersRow(folders, cap),
  }
  rows.docs.more = Math.max(0, rows.docs.items.length - cap)
  rows.docs.items = rows.docs.items.slice(0, cap)
  return rows
}
function foldersRow(folders, cap = 50) {
  const items = [...folders.values()].map(g => ({ dir: g.dir, name: g.name, files: [...g.files.values()] })).sort((x, y) => y.files.length - x.files.length)
  return { items: items.slice(0, cap), count: items.length, files: items.reduce((n, g) => n + g.files.length, 0), more: Math.max(0, items.length - cap) }
}
/**
 * Completa las filas del registro de eventos con lo que el chat normal ya guarda en los METADATOS de cada respuesta
 * (la ruta de chat no escribe en el registro): fuentes web con título, memoria usada, documentos del proyecto, skill.
 * Idempotente y sin duplicados (las URL y los nombres son la clave). No toca `rows`; devuelve filas nuevas.
 */
export function mergeUsedFromMessages(rows, messages, cap = 50) {
  const out = { ...rows }
  const web = new Map((rows.web?.items || []).map(g => [g.domain, { domain: g.domain, urls: new Set(g.urls), titles: { ...(g.titles || {}) } }]))
  let searches = rows.web?.searchCount ?? (rows.web?.searches || []).length
  const memItems = new Map((rows.memory?.items || []).map(i => [i.key, i]))
  const skills = new Map((rows.skills?.items || []).map(i => [i.name, i]))
  const docs = new Set()
  let recalls = 0, profile = false
  for (const m of messages || []) {
    if (m.role !== 'assistant' || m.streaming) continue
    const md = m.metadata || {}
    const ws = Array.isArray(md.web_sources) ? md.web_sources : []
    for (const w of ws) {
      if (!w?.url) continue
      const d = domainOf(w.url); const g = web.get(d) || { domain: d, urls: new Set(), titles: {} }
      g.urls.add(w.url); if (w.title) g.titles[w.url] = w.title; web.set(d, g)
    }
    if (md.web_search || md.web_used || ws.length) searches++
    if (md.memories_used) recalls += Number(md.memories_used) || 0
    if (md.memory_profile) profile = true
    for (const d of md.rag_sources || []) docs.add(String(d))
    if (md.skill_used && !skills.has(md.skill_used)) skills.set(md.skill_used, { name: md.skill_used, uses: 1 })
  }
  const groups = [...web.values()].map(g => ({ domain: g.domain, count: g.urls.size, urls: [...g.urls], titles: g.titles })).sort((a, b) => b.count - a.count)
  const sources = groups.reduce((n, g) => n + g.count, 0)
  out.web = { items: groups.slice(0, cap), count: sources, sources, domains: groups.length, searches: rows.web?.searches || [], searchCount: searches, more: Math.max(0, groups.length - cap) }
  if (searches && !sources) out.web.count = 0
  if (profile && !memItems.has('__profile')) memItems.set('__profile', { key: '__profile', title: '', kind: 'profile', state: 'read' })
  if (recalls && !memItems.has('__recalls')) memItems.set('__recalls', { key: '__recalls', title: '', kind: 'recalls', n: recalls, state: 'read' })
  else if (recalls) memItems.set('__recalls', { ...memItems.get('__recalls'), n: recalls })
  const mem = [...memItems.values()]
  out.memory = { items: mem.slice(0, cap), count: mem.length, more: Math.max(0, mem.length - cap) }
  out.skills = { items: [...skills.values()].slice(0, cap), count: skills.size, more: Math.max(0, skills.size - cap) }
  out.docs = { items: [...docs].slice(0, cap).map(d => ({ path: d, name: d, project: true })), count: docs.size, more: Math.max(0, docs.size - cap) }
  return out
}
/** UX-006: una fila de «Usado en esta sesión» está vacía si no tiene NADA que mostrar en su menú (antes bastaba `count`, y se abría un
 *  menú sin elementos). La web también cuenta si solo hay búsquedas. */
export function usedRowEmpty(id, row) {
  if (!row) return true
  const items = (row.items || []).length
  return id === 'web' ? !(items || (row.searches || []).length) : !items
}

/** «primer elemento +N»: N cuenta ELEMENTOS DISTINTOS, no eventos. */
export function rowSummary(row, firstOf) {
  if (!row.count) return ''
  const first = firstOf(row.items[0])
  return row.count > 1 ? `${first} +${row.count - 1}` : first
}

// ── geometría de la animación de salto (referencia del maestro; verificada solo con tests de valores) ───────────
export function railPath(from, to, gutterX, maxR = 16) {
  const dy = Math.abs(to.y - from.y)
  if (dy < 1) return ''
  const dir = to.y < from.y ? -1 : 1
  const r = Math.max(2, Math.min(maxR, dy / 2, from.x - gutterX))
  const sweep = dir === -1 ? 1 : 0
  return [`M ${from.x} ${from.y}`, `H ${gutterX + r}`,
    `A ${r} ${r} 0 0 ${sweep} ${gutterX} ${from.y + dir * r}`,
    `V ${to.y - dir * r}`,
    `A ${r} ${r} 0 0 ${sweep} ${gutterX + r} ${to.y}`, `H ${to.x}`].join(' ')
}
export function railDuration(dist) { return Math.round(Math.min(700, Math.max(260, 180 + dist * 0.6))) }
/** ¿Se anima el raíl? No si la distancia supera ~8 pasos o el destino no está montado. */
export function railPlan({ fromIdx, toIdx, mounted = true, reducedMotion = false }) {
  if (reducedMotion || !mounted || Math.abs(toIdx - fromIdx) > 8 || fromIdx === toIdx) return { rail: false, highlight: true }
  return { rail: true, highlight: true }
}

// ── accesibilidad: solo anunciar cambios de PASO, con límite de frecuencia ────────────────
export function announcement(prev, next, now = 0, lastAt = -Infinity, minGap = 1500) {
  if (!next || now - lastAt < minGap) return null
  const a = prev?.steps?.find(s => s.status === ST.RUN)?.id
  const b = next.steps.find(s => s.status === ST.RUN)
  if (b && b.id !== a) return { text: b.text, kind: 'start' }
  if (prev && !b && a && next.steps.every(s => s.status !== ST.RUN)) return { text: '', kind: 'end' }
  return null
}

/**
 * Estado del tramo de línea que baja de un paso al siguiente en el panel de Progreso (puro, probado):
 *  'done'   el paso está hecho y el siguiente también → tramo completo (verde)
 *  'active' el paso está hecho y el siguiente es el que corre (o espera) → tramo que llega al paso activo (verde → acento)
 *  ''       en cualquier otro caso → tramo gris (lo que aún no se ha recorrido)
 */
export function segmentState(cur, next) {
  if (!cur || !next || cur.status !== ST.DONE) return ''
  if (next.status === ST.DONE) return 'done'
  if (next.status === ST.RUN || next.status === ST.WAIT || next.status === ST.NORESP) return 'active'
  return ''
}
