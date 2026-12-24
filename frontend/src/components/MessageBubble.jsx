import '../styles/MessageBubble.css'
import { t as t17 } from './../stores/i18n.js'
import { onMount } from 'solid-js'
import { outputCards, outputProgress, watchAnswer } from '../services/reveal.js'
import { toast } from './Toaster.jsx'
/**
 * MessageBubble.jsx — Burbuja de mensaje mejorada.
 * - Copy de bloques de código con un click
 * - Specialist badge inline cuando hay metadata
 * - Indicador de error visual
 * - Latencia + especialistas en el footer del mensaje
 */
const AgentSteps = lazy(() => import('./AgentSteps.jsx'))          // 13-dic (rendimiento): solo en respuestas del agente
import { lineageRows } from '../widgets/lineage.js'
import { agentRun } from '../stores/agent.js'
import { showBadges, showThinking } from '../stores/settings'
import ThinkingBlock from './ThinkingBlock.jsx'
import { playSound } from '../services/sound.js'
import { isPro } from '../stores/edition.js'
import { openPreview } from '../stores/preview.js'
import { convPlace } from '../stores/place.js'
import { t } from '../stores/i18n.js'
import { saveTextFile } from '../services/download.js'
import { Show, createSignal, createEffect, createMemo, createRoot, For, Index, onCleanup, lazy, Suspense } from 'solid-js'
import { Portal } from 'solid-js/web'
import { streamContent, streamSpecialist, streamProgress, streamPlaceholder, streamSteps, streamThinking } from '../stores/chat.js'
import ChatSteps from './ChatSteps.jsx'   // UI7-STEPS
import FileCards from './FileCards.jsx'    // UI7-FILE
import { imagenesCompletas, chatState, canRedoLast, goToBranch, conversations, activeConvId, summarizeRange } from '../stores/chat.js'
import { tp } from '../services/pmnText.js'
import { ttsAvailable } from '../services/voice.js'
import { startOverview } from '../stores/overview.js'
import { branchInfo } from '../services/branches.js'
import { emit } from '../stores/events.js'
import TooLongNotice from './TooLongNotice.jsx'
import CodeSandbox from './CodeSandbox.jsx'
import { renderMarkdown, setTableLabels } from '../services/markdown.js'
import MdHtml from './MdHtml.jsx'
import PlanCard from './PlanCard.jsx'
import { setSendRequest } from '../stores/chat.js'
import { acceptEscalation } from '../services/escalation.js'
import { armBoost, armedBoost, powerText, alreadyBoosted } from '../services/powerBoost.js'
import { makeIncremental, reuseParts } from '../services/incremental.js'
import { tableToRows, toMarkdown, toTSV, toCSV } from '../services/tables.js'
import { usableSelection, buildSelectionPrompt, SEL_MAX } from '../widgets/selectionEdit.js'
import Icon from './Icon'
import CutNotice from './CutNotice'
import CommitmentCard from './CommitmentCard.jsx'                // NEW-42: compromiso pendiente con texto, destinatarios e importe
import { viewMode } from '../stores/viewmode.js'      // UX-008: modo global; la vista de la sesión (CODE-09) manda si existe


const SPEC_COLORS = {
  'software-engineering': '#5b9cf6',
  'generalist':           '#00d4aa',
  'it-ops':               '#34d399',
  'technical-writer':     '#a78bfa',
  'verifier':             '#fbbf24',
  'summarizer':           '#f472b6',
  'orchestrator':         '#94a3b8',
}

function CodeBlock({ code, lang }) {
  const [copied, setCopied] = createSignal(false)
  const execLangs = ['python', 'py', 'javascript', 'js', 'bash', 'sh']
  const canRun = () => execLangs.includes((lang || '').toLowerCase())
  const normLang = () => {
    const l = (lang || '').toLowerCase()
    if (l === 'py') return 'python'
    if (l === 'js') return 'javascript'
    if (l === 'sh') return 'bash'
    return l || 'python'
  }

  function copy() {
    navigator.clipboard.writeText(code)
    playSound('copy')
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  // Extensión de archivo según el lenguaje, para descargar el bloque.
  const EXT = {
    python: 'py', py: 'py', javascript: 'js', js: 'js', typescript: 'ts',
    bash: 'sh', sh: 'sh', json: 'json', yaml: 'yml', yml: 'yml', html: 'html',
    css: 'css', sql: 'sql', java: 'java', go: 'go', rust: 'rs', c: 'c',
    cpp: 'cpp', markdown: 'md', md: 'md', dockerfile: 'Dockerfile',
  }

  async function download() {
    const l = (lang || 'txt').toLowerCase()
    const ext = EXT[l] || 'txt'
    const name = ext === 'Dockerfile' ? 'Dockerfile' : `andromeda-snippet.${ext}`
    const r = await saveTextFile(name, code)
    if (r.ok) toast.success(t('mb.saved_to_downloads'))
    else toast.error(t('mb.save_error'))
  }
  return (
    <div class="answer-code">
      <div class="messagebubble-div-display-0">
        <span class="messagebubble-span-font-size-1">{lang || 'code'}</span>
        <div class="messagebubble-div-display-2">
          <button
            onClick={download}
            class="messagebubble-button-background-3"
            onMouseEnter={e => e.currentTarget.style.color = 'var(--text-1)'}
            onMouseLeave={e => e.currentTarget.style.color = 'var(--text-3)'}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" class="messagebubble-svg-vertical-align-4"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>{t('mb.download')}
          </button>
          <button
            onClick={copy}
            class="messagebubble-button-background-3"
            onMouseEnter={e => e.currentTarget.style.color = 'var(--text-1)'}
            onMouseLeave={e => e.currentTarget.style.color = 'var(--text-3)'}
          >
            {copied() ? '✓ ' + t('mb.copied') : '⎘ ' + t('mb.copy')}
          </button>
        </div>
      </div>
      <pre class="messagebubble-pre-background-5">
        <code class="messagebubble-code-font-family-6">{code}</code>
      </pre>
      <Show when={canRun()}>
        <CodeSandbox code={code} language={normLang()} />
      </Show>
    </div>
  )
}

// Gráficos y cuestionarios declarativos; si el JSON no es válido, se ve como código normal.
// PERF-2: ChartBlock, QuizBlock y chartspec/quizspec se cargan bajo demanda (RichBlock.jsx) y solo para esos lenguajes;
// mientras llega el trozo se reserva un hueco con el marco y un alto parecido al final para que la burbuja no salte.
const RichBlock = lazy(() => import('./RichBlock.jsx'))
const RICH_LANGS = new Set(['chart', 'motion', 'quiz', 'flashcards'])
let richPedido = false
const RICH_OPEN = /```(chart|motion|quiz|flashcards)\b/i
// En cuanto se abre uno de esos bloques (aún en streaming) se pide el trozo: al cerrarse el bloque ya está cargado.
const preloadRich = (text) => { if (!richPedido && RICH_OPEN.test(text)) { richPedido = true; import('./RichBlock.jsx').catch(() => { richPedido = false }) } }
function richGap(lang, content) {
  if (lang === 'chart') return { cls: 'chart-block', h: 340 }
  if (lang === 'motion') return { cls: 'chart-block', h: 460 }
  if (lang === 'flashcards') return { cls: 'quiz-block', h: 220 }
  const n = (String(content || '').match(/"q"\s*:/g) || []).length || 1      // una pregunta ≈ enunciado + opciones
  return { cls: 'quiz-block', h: Math.min(60 + n * 200, 2400) }
}
function CodeOrRich(props) {
  const lang = () => String(props.lang || '').toLowerCase()
  const code = () => <CodeBlock code={props.content} lang={props.lang} />
  return (
    <Show when={RICH_LANGS.has(lang())} fallback={code()}>
      <Suspense fallback={(() => { const g = richGap(lang(), props.content); return <div class={g.cls} aria-busy="true" data-view="messagebubble-0" style={`--messagebubble-0-min-height:${g.h}px`} /> })()}>
        <RichBlock lang={props.lang} content={props.content} fallback={code()} />
      </Suspense>
    </Show>
  )
}

function renderContent(text, streaming = false) {
  if (!text) return []
  const parts = []
  const codeBlockRe = /```(\w*)\n?([\s\S]*?)```/g
  let last = 0, m
  while ((m = codeBlockRe.exec(text)) !== null) {
    if (m.index > last) parts.push({ type: 'text', content: text.slice(last, m.index) })
    parts.push({ type: 'code', lang: m[1], content: m[2].trim() })
    last = m.index + m[0].length
  }
  // UI7-PRINT: mientras se escribe, un bloque de código aún sin cerrar ya se pinta como código (antes salía como texto plano
  // hasta el cierre: el CSS de una web generada aparecía como párrafos sueltos). Solo en streaming: el mensaje final no cambia.
  const open = streaming ? /(^|\n)```(\w*)[^\n]*\n([\s\S]*)$/.exec(text.slice(last)) : null
  if (open) {
    const pre = text.slice(last, last + open.index + open[1].length)
    if (pre.trim()) parts.push({ type: 'text', content: pre })
    parts.push({ type: 'code', lang: open[2], content: open[3].replace(/\s+$/, ''), open: true })
    return parts
  }
  if (last < text.length) parts.push({ type: 'text', content: text.slice(last) })
  return parts
}

// UI7-PRINT: la cola que aún se está escribiendo se AÑADE (no se reemplaza): cada trozo nuevo entra con un fundido corto, así el texto
// aparece de arriba abajo como «por arte de magia» y sin parpadeos. Si la cola cambia de raíz (pasó a la parte estable), se reinicia.
function LiveTail(props) {
  let el, prev = ''
  createEffect(() => {
    const txt = props.text() || ''
    if (!el) return
    if (!txt.startsWith(prev) || txt.length < prev.length) { el.textContent = ''; prev = '' }
    const add = txt.slice(prev.length)
    if (add) {
      const sp = document.createElement('span')
      sp.className = 'md-fresh'
      sp.textContent = add
      el.appendChild(sp)
      if (el.childNodes.length > 60) {                       // compacta: los trozos ya asentados pasan a un solo nodo de texto
        const keep = [...el.childNodes].slice(-20), head = [...el.childNodes].slice(0, -20).map(n => n.textContent).join('')
        el.textContent = ''; el.append(document.createTextNode(head), ...keep)
      }
    }
    prev = txt
  })
  return <div class="md-live" aria-live="off"><p class="md-tail md-tail7" ref={el} /></div>
}

// El render (y la política de imágenes y enlaces, F88) vive en services/markdown.js.
const renderText = (c) => {
  setTableLabels({ md: t('mb.table_md'), sheet: t('mb.table_sheet'), csv: t('mb.table_csv') })      // idioma activo
  return renderMarkdown(c)
}

// PERF-ARCH 2: texto de una parte. La ÚLTIMA parte de un mensaje en streaming se pinta incrementalmente (solo se re-parsea lo ya
// «estable», hasta el último salto de bloque; la cola va como texto plano): antes se re-parseaba TODO el texto en cada fotograma.
// El resto de partes (y todo mensaje terminado) se renderizan completas, una vez.
function TextPart(props) {
  const inc = makeIncremental(renderText, { hold: props.hold })
  const r = createMemo(() => (props.live() ? inc(props.text()) : null))
  const blocks = createMemo(() => r()?.blocks)
  const tail = createMemo(() => r()?.tailHtml || '')
  return (
    <Show when={r()} fallback={<MdHtml html={renderText(props.text())} onClick={props.onClick} />}>
      <For each={blocks()}>{block =>
        <MdHtml class="md-content md-closed" html={block.html} onClick={props.onClick} />
      }</For>
      <Show when={tail()}><LiveTail text={() => r()?.tail || ''} /></Show>
    </Show>
  )
}

// Barra de las tablas (Fase 20.2): un solo manejador para todo el mensaje; solo actúa sobre botones con data-tact.
async function tableClick(e) {
  const btn = e.target.closest?.('button[data-tact]')
  if (!btn) return
  const table = btn.closest('.md-table')?.querySelector('table')
  if (!table) return
  const rows = tableToRows(table), act = btn.dataset.tact
  try {
    if (act === 'csv') {
      const r = await saveTextFile('andromeda-tabla.csv', '\ufeff' + toCSV(rows), 'text/csv;charset=utf-8')
      btn.dataset.done = r.ok ? '1' : 'err'
    } else {
      await navigator.clipboard.writeText(act === 'md' ? toMarkdown(rows) : toTSV(rows))
      playSound('copy'); btn.dataset.done = '1'
    }
  } catch { btn.dataset.done = 'err' }
  setTimeout(() => { delete btn.dataset.done }, 1600)
}

const [aprobadas, setAprobadas] = createSignal({})
async function aprobarAccion(fa) {
  try {
    const r = await fetch('/api/files/actions/approve', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                         body: JSON.stringify({ digest: fa.digest }) })
    const d = await r.json().catch(() => ({}))
    setAprobadas({ ...aprobadas(), [fa.digest]: r.ok && d.ok ? `✓ ${d.detail || ''}` : t('perm.expired') })
    if (r.ok && d.ok && d.path) openPreview(d.path)
  } catch { setAprobadas({ ...aprobadas(), [fa.digest]: t('perm.expired') }) }
}

// Un único memo compartido: cada burbuja se suscribe a él y no a la lista entera.
const lastMsgId = createRoot(() => createMemo(() => chatState.messages.at(-1)?.id))

export default function MessageBubble(props) {
  const [copied, setCopied] = createSignal(false)
  const isUser    = () => props.message.role === 'user'
  const [editing, setEditing] = createSignal(false)
  const [draft, setDraft] = createSignal('')
  const idx = () => chatState.messages.findIndex(m => m.id === props.message.id)
  const branch = () => branchInfo(props.message)   // el mensaje ya lleva sus ramas: sin findIndex por burbuja (era cuadrático)
  const canEdit = () => isUser() && !chatState.isStreaming && !props.message.attachments
  const saveEdit = () => { const text = draft().trim(); if (!text) return; setEditing(false); emit('chat:edit-at', { id: props.message.id, text }) }
  // Editar solo un fragmento de la respuesta: se captura al soltar la selección dentro del texto y se pide un cambio acotado.
  let bodyEl, answer
  onMount(() => {
    if (props.message.streaming && answer) onCleanup(watchAnswer(answer, props.message.id))
  })

  let awaitingText = !!props.message.streaming
  createEffect(() => {
    if (!awaitingText || !content()) return
    awaitingText = false
    requestAnimationFrame(() => {
      if (!bodyEl?.isConnected || document.body.classList.contains('no-anim') || matchMedia('(prefers-reduced-motion: reduce)').matches) return
      bodyEl.animate?.([{opacity:0,transform:'translateY(4px)'},{opacity:1,transform:'none'}], {duration:220,easing:'ease-out'})
    })
  })
  const [sel, setSel] = createSignal('')
  const [selAsk, setSelAsk] = createSignal(false)
  const [selInst, setSelInst] = createSignal('')
  const captureSel = () => {
    if (isUser() || isStream() || chatState.isStreaming || selAsk()) return
    const s = window.getSelection?.()
    const txt = s && !s.isCollapsed && bodyEl && bodyEl.contains(s.anchorNode) && bodyEl.contains(s.focusNode) ? s.toString() : ''
    setSel(usableSelection(txt) ? txt.trim() : '')
  }
  const closeSel = () => { setSel(''); setSelAsk(false); setSelInst('') }
  const sendSel = () => {
    const p = buildSelectionPrompt(t('mb.sel.prompt'), sel(), selInst())
    if (!p) return
    closeSel(); window.getSelection?.()?.removeAllRanges()
    emit('chat:edit-selection', { prompt: p })
  }
  const [zoom, setZoom] = createSignal(null)   // imagen ampliada
  const [zoomOut, setZoomOut] = createSignal(false)
  // Cierre con animación de salida (antes desaparecía de golpe).
  const cerrarZoom = () => { setZoomOut(true); setTimeout(() => { setZoom(null); setZoomOut(false) }, 220) }
  // El escuchador de Escape solo existe mientras hay una imagen ampliada: antes
  // cada mensaje del chat registraba el suyo (100 mensajes, 100 escuchadores).
  const escZoom = (e) => { if (e.key === 'Escape') cerrarZoom() }
  createEffect(() => {
    if (!zoom()) return
    document.addEventListener('keydown', escZoom)
    onCleanup(() => document.removeEventListener('keydown', escZoom))
  })
  // Función: el error se escribe en el mensaje que ya se mostraba (al fallar
  // una respuesta); leído una vez, la burbuja no pasaba a estilo de error.
  const isError   = () => props.message.error
  const isStream  = () => props.message.streaming
  // P61: no reemplazar lo ya pintado mientras el usuario selecciona texto dentro de esta burbuja
  const selEnBurbuja = () => { try { const s = window.getSelection?.(); return !!(s && !s.isCollapsed && bodyEl && bodyEl.contains(s.anchorNode)) } catch { return false } }
  // UI7-PRINT: «acumula un poco antes de pintar» (como Claude o ChatGPT): el texto se muestra cuando hay un primer bloque o tras 450 ms,
  // no letra a letra desde el primer token. Mientras tanto siguen a la vista los pasos.
  const [prerollDone, setPrerollDone] = createSignal(false)
  let prerollTimer = null
  createEffect(() => {
    if (!isStream() || prerollDone()) return
    const c = streamContent()
    if (c.length >= 140 || c.includes('\n\n')) setPrerollDone(true)
    else if (c && !prerollTimer) prerollTimer = setTimeout(() => setPrerollDone(true), 450)
  })
  onCleanup(() => clearTimeout(prerollTimer))
  // El texto que el agente va escribiendo llega por su propio canal: sin esto no se veía nada hasta el final del turno.
  // De qué carpeta son las imágenes de la actividad
  const media = () => { const c = conversations().find(x => x.id === activeConvId()); return { folderId: c?.code?.folderId || '', projectId: c?.projectId || '' } }
  const agentLive = () => isStream() && ['running', 'waiting_approval'].includes(agentRun().status) ? (agentRun().live || '') : ''
  const content   = () => isStream() ? ((prerollDone() ? streamContent() : '') || agentLive()) : (props.message.content || '')
  const specialist= () => isStream() ? streamSpecialist() : null
  // Función, no valor: los metadatos llegan al TERMINAR la respuesta, y
  // finalizeMessage los escribe en el mismo objeto. Leídos una sola vez al
  // crear la burbuja, se quedaban en null hasta volver a montarla: no aparecía
  // el archivo creado, ni la latencia, y los votos 👍/👎 se enviaban sin
  // request_id (nunca se asociaban a su respuesta ni llegaban al corpus).
  const meta      = () => props.message.metadata
  const files = createMemo(() => isUser() ? [] : isStream()
    ? outputCards(agentRun().outputs)
    : outputCards(meta()?.agent_outputs,meta()?.file_actions,convPlace()))
  const progress = createMemo(() => outputProgress(
    isStream() ? agentRun().steps : meta()?.agent_steps,
    isStream() && ['running','waiting_approval'].includes(agentRun().status) ? agentRun().trace : [],
    files(),
  ))

  const sessView  = () => conversations().find(c => c.id === activeConvId())?.view || null   // CODE-09: vista de la sesión (null = ajustes globales)
  const [feedback, setFeedback] = createSignal(null)   // 'up' | 'down' | null
  const [showOrigin, setShowOrigin] = createSignal(false)

  async function sendFeedback(positive) {
    const next = positive ? 'up' : 'down'
    const newVal = feedback() === next ? null : next
    setFeedback(newVal)
    if (newVal === null) return            // se deseleccionó: no enviar
    try {
      const r = await fetch('/api/feedback', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          request_id: meta()?.request_id || '',
          positive,
          model: meta()?.models_used ? Object.values(meta().models_used)[0] : null,
          ab_experiment: meta()?.ab_experiment || null,
          ab_variant: meta()?.ab_variant || null,
        }),
      })
      if (!r.ok) throw new Error('HTTP ' + r.status)
      // P35: el voto alimenta el aprendizaje del router (solo nivel y señales; nunca el texto; nada en incógnito)
      if (meta()?.power_level && !meta()?.incognito) {
        fetch('/api/routing/feedback', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ request_id: meta()?.request_id || '', level: meta().power_level, score: meta()?.complexity || 0,
                                 features: {}, thumbs: positive ? 1 : -1 }) }).catch(() => {})
      }
      // Confirmación explícita: sin esto el usuario no sabe si se registró.
      toast.success(t('mb.fb_thanks'))
    } catch {
      // Si falla, revertir el estado en vez de fingir que se guardó.
      setFeedback(null)
      toast.error(t('mb.fb_error'))
    }

  }

  function copyAll() {
    navigator.clipboard.writeText(content())
    playSound('copy')
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  const [docMenu, setDocMenu] = createSignal(false)
  async function exportDocument(fmt) {
    try {
      // save_to_disk: el backend escribe el archivo en Descargas. Sin esto, en
      // la app de escritorio la ventana navega al binario y no hay vuelta atrás.
      const resp = await fetch('/api/documents/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          content: content(),
          format: fmt,
          title: 'Andromeda ' + new Date().toLocaleDateString(),
          save_to_disk: true,
        }),
      })
      if (!resp.ok) throw new Error('HTTP ' + resp.status)
      const data = await resp.json()
      data?.saved ? toast.success(t('mb.saved_to_downloads')) : toast.error(t('mb.save_error'))
    } catch (e) {
      console.error('Error exportando documento:', e)
      toast.error(t('mb.save_error'))
    }

  }

  // PERF-ARCH 2: memo + identidad estable de las partes sin cambios (ver reuseParts): en streaming solo se re-pinta la última.
  let _prevParts = []
  const parts = createMemo(() => { if (isUser()) return null; const c = content(); preloadRich(c); return (_prevParts = reuseParts(_prevParts, renderContent(c, isStream()))) })

  return (
    <div ref={answer} class={`msg ${isUser() ? 'msg-user' : 'msg-ai'}`}>
      {/* Specialist badge — solo para respuestas de IA */}
      {/* Distintivos de orquestación (especialista, estrategia, nivel, confianza):
          solo tienen sentido en Pro, con varias IAs. En Lite eran ruido. */}
      <Show when={isPro() && showBadges() && !isUser() && (specialist() || meta()?.specialists_used?.length > 0)}>
        <div class="messagebubble-div-display-7">
          <For each={specialist() ? [specialist()] : (meta()?.specialists_used || [])}>
            {(sid) => (
              <span data-view="messagebubble-1" style={`--messagebubble-1-background:${SPEC_COLORS[sid] || '#555'}18;--messagebubble-1-border:1px solid ${SPEC_COLORS[sid] || '#555'}33;--messagebubble-1-color:${SPEC_COLORS[sid] || 'var(--text-3)'}`}>
                {sid}
                <Show when={meta()?.models_used?.[sid]}>
                  <span data-view="messagebubble-2" title={`${t17('msg.reply_model')}: ${meta().models_used[sid]}`}>
                    {meta().models_used[sid]}
                  </span>
                </Show>
              </span>
            )}
          </For>

        </div>
      </Show>

      <Show when={!isUser() && props.message.streaming && agentRun().status !== 'idle'}>
        <AgentSteps live media={media()} startedAt={agentRun().startedAt} running={['starting', 'running', 'waiting_approval'].includes(agentRun().status)}
          steps={agentRun().steps} approvals={agentRun().approvals} warnings={agentRun().warnings}
          activity={agentRun().activity} phase={agentRun().phase} plan={agentRun().plan} subagents={agentRun().subagents} team={agentRun().team} writing={!!agentLive()} />
      </Show>
      <Show when={!isUser() && (sessView() ? sessView() !== 'normal' : (showThinking() || ['thinking', 'verbose'].includes(viewMode()))) && (isStream() ? (agentRun().thinking || streamThinking()) : meta()?.thinking)}>
        <ThinkingBlock text={isStream() ? (agentRun().thinking || streamThinking()) : meta().thinking} />
      </Show>
      {/* UI7-CHAT: la skill activada, la latencia y el contexto ya no se pintan en el chat (siguen en metadatos y Diagnóstico) */}
      <Show when={!isUser() && (meta()?.agent_steps?.length || meta()?.agent_claims?.length || meta()?.agent_subagents?.length || meta()?.agent_team?.length)}>
        <AgentSteps media={media()} elapsed={meta()?.agent_elapsed} steps={meta().agent_steps || []}   /* UI7-STEPS: la vista «normal» los pliega, ya no los borra */ subagents={meta().agent_subagents} team={meta().agent_team} approvals={[]} running={false}
          claims={meta().agent_claims} dismissed={meta().claims_dismissed} messageId={props.message.id} />
      </Show>

      <Show when={!isUser() && meta()?.agent_resume && props.message.id === lastMsgId()}>
        <div class="resume-card" role="status" data-testid="resume-card">
          <span>{t('resume.' + meta().agent_resume.reason)}{meta().agent_resume.total ? ` (${meta().agent_resume.done}/${meta().agent_resume.total})` : ''}</span>
          <button class="btn btn-primary btn-xs" data-testid="resume-btn" onClick={() => setSendRequest(meta().agent_resume.prompt)}>{t('resume.continue')}</button>
        </div>
      </Show>

      <Show when={!isUser() && meta()?.plan_card}><PlanCard message={props.message} /></Show>

      {/* 15-dic: el orquestador sugiere MÁS POTENCIA del MISMO modelo (contexto/razonamiento); antes que cambiar de LLM */}
      <Show when={!isUser() && !isStream() && props.message.id === lastMsgId() && (meta()?.power_suggestion || agentRun().power) && !alreadyBoosted(activeConvId(), meta()?.power_suggestion || agentRun().power)}>
        {(() => {
          const s = () => meta()?.power_suggestion || agentRun().power
          return (
            <div class="esc-card pw-card" role="status" data-testid="power-card">
              <span>{powerText(s(), t, 'pw.' + s().reason)}{s().think_to && !s().think_from ? ' ' + t('pw.think') : ''}</span>
              <button class="btn btn-glass btn-xs" data-testid="power-accept" aria-pressed={armedBoost(activeConvId())?.message===props.message.id} onClick={() => armBoost(s(),activeConvId(),props.message.id)}>{armedBoost(activeConvId())?.message===props.message.id ? '✓ ' + t('pw.next') + ' · ' + t('ux.power.' + s().to_level) : powerText(s(), t, 'pw.accept')}</button>
            </div>
          )
        })()}
      </Show>

      <Show when={!isUser() && !isStream() && agentRun().escalation && props.message.id === lastMsgId()}>
        <div class="esc-card" role="status">
          <span>{t('esc.' + agentRun().escalation.reason).replace('{to}', agentRun().escalation.to_model)}</span>
          <button class="btn btn-glass btn-xs" onClick={() => acceptEscalation(agentRun().escalation, emit)}>{t('esc.accept').replace('{to}', agentRun().escalation.to_model)}</button>
        </div>
      </Show>

      {/* Bubble */}
      {/* Adjuntos del mensaje, encima de la burbuja (como en Claude). Antes la
          imagen se enviaba pero no quedaba ningún rastro visible en el chat. */}
      <Show when={isUser() && (props.message.attachments?.images?.length || props.message.attachments?.files?.length)}>
        <div class="msg-attachments">
          <For each={props.message.attachments?.images || []}>
            {(src) => (
              <button class="att-image" onClick={() => setZoom(imagenesCompletas.get(src) || src)} aria-label={t('chat.open_image')}>
                <img src={src} alt="" loading="lazy" />
              </button>
            )}
          </For>
          <For each={props.message.attachments?.files || []}>
            {(f) => (
              <div class="att-file" title={f.name}>
                <span class="att-file-icon" aria-hidden="true"><Icon name="file" size={16} /></span>
                <span class="att-file-name">{f.name}</span>
              </div>
            )}
          </For>
        </div>
      </Show>
      <Show when={zoom()}>
        {/* Portal: dentro del mensaje, las capas de la conversación recortaban
            el zoom y el desenfoque no cubría toda la ventana. */}
        <Portal>
          <div class={`att-zoom ${zoomOut() ? 'out' : ''}`} onClick={cerrarZoom} role="dialog" aria-modal="true">
            <button class="att-zoom-close" onClick={cerrarZoom} aria-label={t('prev.close')}>✕</button>
            <img src={zoom()} alt="" onClick={(e) => e.stopPropagation()} />
          </div>
        </Portal>
      </Show>
      <div class={`bubble ${isUser() ? 'bubble-user' : isError() ? 'bubble-error' : 'bubble-ai'}`}>
        <Show when={isUser() && !editing()}>
          <span class="messagebubble-span-white-space-8">{content()}</span>
        </Show>
        <Show when={isUser() && editing()}>
          <div class="msg-edit">
            <textarea class="g-input msg-edit-ta" rows="3" value={draft()} aria-label={t('mb.edit_msg')}
              onInput={(e) => setDraft(e.currentTarget.value)}
              onKeyDown={(e) => { if (e.key === 'Escape') setEditing(false); if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) saveEdit() }} />
            <div class="msg-edit-actions">
              <button class="btn" onClick={() => setEditing(false)}>{t('common.cancel')}</button>
              <button class="btn btn-primary" disabled={!draft().trim()} onClick={saveEdit}>{t('mb.save_send')}</button>
            </div>
          </div>
        </Show>
        <Show when={!isUser()}>
          {/* Indicador multi-IA: mientras trabajan y aún no hay respuesta final */}
          <Show when={isStream() && streamProgress() && !content()}>
            <div class="messagebubble-div-display-9">
              <span class="spin messagebubble-span-width-10"  />
              <span>
                {(() => {
                  const p = streamProgress()
                  const n = p?.working?.length || 0
                  return `${n} ${n === 1 ? 'IA analizando' : 'IAs colaborando en'} tu pregunta · fusionando respuestas…`
                })()}
              </span>
            </div>
          </Show>
          {/* Lite (1 IA): frase de espera mientras el modelo carga, sin contenido aún.
              Fallback: si está en streaming sin placeholder ni contenido (p.ej. al
              volver de otra pantalla), mostramos igualmente un indicador para que
              nunca quede "colgado" sin feedback visual. */}
          {/* UI7-STEPS: pasos reales de la respuesta (pensar → buscar → leer → escribir) en vez de una sola frase */}
          <Show when={isStream() && !streamProgress() && agentRun().status === 'idle'}>
            <Show when={streamSteps().length} fallback={
              <Show when={!content()}>
                <div class="cs live"><ol class="cs-list"><li class="cs-step now"><span class="cs-node" aria-hidden="true" />
                  <span class="cs-label shimmer" role="status" aria-live="polite">{streamPlaceholder() || t('chat.thinking')}</span></li></ol></div>
              </Show>}>
              <ChatSteps live steps={streamSteps()} writing={!!content()} meta={null} />
            </Show>
          </Show>
          <Show when={!isStream() && meta()?.chat_steps?.length}>
            <ChatSteps steps={meta().chat_steps} meta={meta()} showPhases />
          </Show>
          {/* Banner de error accionable (Ollama caído / sin modelo) */}
          <TooLongNotice meta={meta()} editable={props.message.id === lastMsgId() && canRedoLast()} />
          <Show when={meta()?.error_kind && meta().error_kind !== 'too_long'}>
            {(() => {
              const kind = meta().error_kind
              const isOffline = kind === 'ollama_offline'
              const title = isOffline ? t('err.ollama_title') : t('err.model_title')
              const body  = isOffline ? t('err.ollama_body')  : t('err.model_body')
              const cta   = isOffline ? t('err.ollama_cta')   : t('err.model_cta')
              const href  = isOffline ? 'https://ollama.com/download' : null
              return (
                <div class="messagebubble-div-border-11">
                  <div class="messagebubble-div-display-12">
                    <Icon name="warning" size={16} />{title}
                  </div>
                  <div class="messagebubble-div-font-size-13">{body}</div>
                  <div class="messagebubble-div-display-14">
                    <Show when={href}>
                      <a href={href} target="_blank" rel="noopener"
                         class="messagebubble-a-font-size-15">
                        {cta}
                      </a>
                    </Show>
                    <Show when={!href}>
                      <a href="#/models"
                         class="messagebubble-a-font-size-15">
                        {cta}
                      </a>
                    </Show>
                  </div>
                </div>
              )
            })()}
          </Show>
          <Show when={!meta()?.error_kind}>
            <div ref={bodyEl} onMouseUp={captureSel} onKeyUp={captureSel}>
            <Index each={parts()}>
              {(part, i) => (
                <Show
                  when={part().type === 'code' && part()}
                  keyed
                  fallback={<TextPart text={() => part().content} live={() => isStream() && i === parts().length - 1} hold={selEnBurbuja} onClick={tableClick} />}
                >
                  {(cp) => { const vivo = () => <div class="code-live7" aria-busy="true"><div class="code-live7-h"><span>{cp.lang || 'code'}</span><span class="shimmer">{t('phase.writing')}</span></div><pre><code>{cp.content}</code></pre></div>
                    // 1.2: un ```chart a medio escribir ya se dibuja con los puntos que hay
                    return !cp.open ? <CodeOrRich content={cp.content} lang={cp.lang} />
                      : /^chart$/i.test(cp.lang) ? <Suspense fallback={vivo()}><RichBlock open lang={cp.lang} content={cp.content} fallback={vivo()} /></Suspense> : vivo()
                  }}
                </Show>
              )}
            </Index>
            </div>
            <Show when={sel() && !selAsk()}>
              <button class="sel-edit-btn" onClick={() => setSelAsk(true)} title={t('mb.sel.tip')}>✎ {t('mb.sel.edit')} <span>({sel().length}/{SEL_MAX})</span></button>
            </Show>
            <Show when={selAsk()}>
              <div class="sel-edit" role="group" aria-label={t('mb.sel.edit')}>
                <blockquote>{sel().length > 200 ? sel().slice(0, 200) + '…' : sel()}</blockquote>
                <input type="text" maxLength="1000" autofocus placeholder={t('mb.sel.ph')} value={selInst()}
                  onInput={e => setSelInst(e.currentTarget.value)}
                  onKeyDown={e => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); sendSel() } else if (e.key === 'Escape') closeSel() }} />
                <div class="sel-edit-actions">
                  <button class="sch-btn primary" disabled={!selInst().trim()} onClick={sendSel}>{t('mb.sel.send')}</button>
                  <button class="sch-btn" onClick={closeSel}>{t('sch.cancel')}</button>
                </div>
              </div>
            </Show>
          </Show>
          <Show when={isStream() && content()}>
            <span class="cursor" />
          </Show>
        </Show>
      </div>

      {/* P36: riesgo del turno (datos privados + contenido externo + salida al exterior) y qué lo elevó */}
      <Show when={!isUser() && meta()?.session_risk && meta().session_risk.risk !== 'bajo'}>
        <div class="session-risk messagebubble-div-margin-16" 
             title={(meta().session_risk.raised_by || []).join(' · ')}>
          {t('perm.risk')}: <b data-view="messagebubble-3" style={`--messagebubble-3-color:${meta().session_risk.risk === 'alto' ? 'var(--red)' : 'var(--amber,#fbbf24)'}`}>
            {t(`perm.risk_${meta().session_risk.risk}`)}</b>
          <Show when={(meta().session_risk.raised_by || []).length}> · {(meta().session_risk.raised_by || []).join(', ')}</Show>
        </div>
      </Show>
      <Show when={!isUser() && (files().length || progress().pending.length || progress().failures.length)}>
        <div class="fc-row">
          <FileCards files={files()} />
          <For each={progress().pending}>{() => (
            <div class="fc fc-pending" aria-busy="true" role="status">
              <div class="fc-main"><div class="fc-cover landscape"/><span class="shimmer">{t('phase.writing')}</span></div>
            </div>
          )}</For>
          <For each={progress().failures}>{target =>
            <div class="fc-failure" role="status"><Icon name="warning" size={16} />
              <span>{t('art.m_fail')} · <bdi>{target}</bdi></span>
            </div>
          }</For>
        </div>
      </Show>
      {/* Acciones de archivo realizadas (crear, editar, borrar…) — feedback claro. P6: las que necesitan aprobación
          (contenido externo en el turno o riesgo alto) llevan un botón; la aprobación caduca a los 120 s. */}
      <Show when={!isUser() && meta()?.file_actions?.length > 0}>
        <div class="action-receipts">
          <For each={meta().file_actions.filter(f => !(f.ok && f.path && f.action === 'write' && !f.needs_approval))}>
            {(fa) => {
              const ICON = { write: 'file', edit: 'edit', append: 'plus', delete: 'trash',
                             mkdir: 'folder', move: 'move', copy: 'copy', read: 'eye', mcp: 'plug' }
              return (<>
                <div class={fa.ok && fa.path && fa.action !== 'delete' ? 'file-chip clickable' : 'file-chip'}
                     role={fa.ok && fa.path ? 'button' : undefined}
                     title={fa.ok && fa.path ? t('prev.open') : undefined}
                     onClick={() => fa.ok && fa.path && fa.action !== 'delete' && openPreview(fa.path, convPlace().project || null, [], convPlace().folder)}
                     data-view="messagebubble-4" style={`--messagebubble-4-background:${fa.ok ? 'var(--hover-surface)' : 'rgba(224,73,75,0.08)'}`}>
                  <Icon name={fa.ok ? (ICON[fa.action] || 'file') : 'warning'} size={16} />
                  <span data-view="messagebubble-5" style={`--messagebubble-5-color:${fa.ok ? 'var(--text-2)' : 'var(--red)'}`}>{fa.detail}</span>
                  <Show when={fa.ok}>
                    <span class="messagebubble-span-font-size-17">✓</span>
                  </Show>
                  <Show when={fa.needs_approval && !aprobadas()[fa.digest]}>
                    <button class="btn btn-primary messagebubble-button-padding-18" 
                            onClick={(e) => { e.stopPropagation(); aprobarAccion(fa) }}>{t('perm.approve')}</button>
                  </Show>
                  <Show when={aprobadas()[fa.digest]}>
                    <span class="messagebubble-span-font-size-19">{aprobadas()[fa.digest]}</span>
                  </Show>
                </div>
                <Show when={fa.commitment}><CommitmentCard c={fa.commitment} /></Show>
              </>)
            }}
          </For>
        </div>
      </Show>
      <Show when={!isUser() && props.message.rawResponses}>
        <details class="messagebubble-details-margin-20">
          <summary class="messagebubble-summary-cursor-21">
            {t17('messagebubble.view_each_ai_s_ui')}
          </summary><div class="disclosure-grid"><div>
          <div class="messagebubble-div-margin-top-22">
            {props.message.rawResponses}
          </div>
        </div></div></details>
      </Show>

      <CutNotice meta={meta()} />
      {/* Footer del mensaje */}
      <div class="msg-meta">
        <Show when={isUser() && branch()}>
          <span class="msg-branch" role="group" aria-label={t('mb.versions')}>
            <button disabled={branch().cur === 0 || chatState.isStreaming} aria-label={t('mb.prev_version')} title={t('mb.prev_version')}
              onClick={() => goToBranch(idx(), branch().cur - 1)}>‹</button>
            <span aria-live="polite">{branch().cur + 1}/{branch().total}</span>
            <button disabled={branch().cur === branch().total - 1 || chatState.isStreaming} aria-label={t('mb.next_version')} title={t('mb.next_version')}
              onClick={() => goToBranch(idx(), branch().cur + 1)}>›</button>
          </span>
        </Show>
        <Show when={canEdit() && !editing()}>
          <button class="msg-edit-btn" onClick={() => { setDraft(content()); setEditing(true) }} title={t('mb.edit_msg')} aria-label={t('mb.edit_msg')}>✎</button>
        </Show>
        <span class="msg-time">
          {new Date(props.message.timestamp || Date.now()).toLocaleTimeString('es-ES', {hour:'2-digit',minute:'2-digit'})}
        </span>
        <Show when={isPro() && meta()?.strategy_used && !isUser()}>
          <span class="messagebubble-span-font-size-1">{meta().strategy_used}</span>
        </Show>
        <Show when={meta()?.output_ai_used && !isUser()}>
          <span class="messagebubble-span-font-size-23" title={t('mb.unified')}><Icon name="sparkle" size={11} /> {t17('messagebubble.combined_ui')}</span>
        </Show>
        <Show when={meta()?.rag_sources?.length && !isUser()}>
          <span class="messagebubble-span-font-size-24"
                title={`${t('rag.sources_tip')}: ${meta().rag_sources.join(', ')}`}><Icon name="book" size={11} /> {meta().rag_sources.length}</span>
        </Show>
        <Show when={isPro() && meta()?.power_tier && !isUser()}>
          <span class="messagebubble-span-font-size-24" title={`${t('msg.power_tip')}: ${meta().power_tier}/4 (${meta().complexity ?? '?'})`}>
            <svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>T{meta().power_tier}
          </span>
        </Show>
        <Show when={isPro() && meta()?.confidence != null && !isUser()}>
          <span
            data-view="messagebubble-6" style={`--messagebubble-6-color:${meta().confidence >= 0.7 ? 'var(--green,#4ade80)' : meta().confidence >= 0.5 ? 'var(--text-3)' : 'var(--amber,#fbbf24)'}`}
            title={`${t17('msg.confidence_estimate')}: ${Math.round(meta().confidence * 100)}%${meta().could_escalate ? ' — ' + t17('msg.larger_model') : ''}`}
          >
            {meta().confidence >= 0.7 ? '●' : meta().confidence >= 0.5 ? '◐' : '○'} {Math.round(meta().confidence * 100)}%
          </span>
        </Show>
        <Show when={!isUser() && !isStream() && props.message.id === lastMsgId() && canRedoLast()}>
          <button class="messagebubble-button-background-25"
            onClick={() => emit('chat:regenerate')} title={t('mb.regenerate')} aria-label={t('mb.regenerate')}>↻</button>
          <button class="messagebubble-button-background-25"
            onClick={() => emit('chat:edit-last')} title={t('mb.edit_resend')} aria-label={t('mb.edit_resend')}>✎</button>
        </Show>
        <Show when={!isStream() && content().length > 0 && !props.message.partial_summary && chatState.messages.length > 6}>
          <button class="mb-sum-btn"
            onClick={async () => { const r = await summarizeRange(idx(), 'upto'); r ? toast.success(tp('pmn.sum_done').replace('{n}', String(r.freed))) : toast.error(tp('pmn.sum_fail')); }}
            title={tp('pmn.sum_upto')} aria-label={tp('pmn.sum_upto')}>⤒</button>
          <button class="mb-sum-btn"
            onClick={async () => { const r = await summarizeRange(idx(), 'from'); r ? toast.success(tp('pmn.sum_done').replace('{n}', String(r.freed))) : toast.error(tp('pmn.sum_fail')); }}
            title={tp('pmn.sum_from')} aria-label={tp('pmn.sum_from')}>⤓</button>
        </Show>
        <Show when={!isUser() && !isStream() && content().length >= 300 && ttsAvailable()}>
          <button class="messagebubble-button-background-26"
            onClick={() => startOverview(content())} title={t('ov.make')} aria-label={t('ov.make')}><Icon name="headphones" /></button>
        </Show>
        <Show when={!isUser() && !isStream() && content().length > 0}>
          <button
            class="messagebubble-button-background-27"
            onClick={copyAll}
            title={t('mb.copy_full')}
          >
            {copied() ? '✓' : '⎘'}
          </button>
          <button
            data-view="messagebubble-7" style={`--messagebubble-7-color:${feedback()==='up' ? 'var(--green)' : 'var(--text-3)'}`}
            onClick={() => sendFeedback(true)}
            title={t('mb.useful')} aria-label={t('mb.useful')}
          ><Icon name="thumbsUp" size={13} /></button>
          <button
            data-view="messagebubble-8" style={`--messagebubble-8-color:${feedback()==='down' ? 'var(--red)' : 'var(--text-3)'}`}
            onClick={() => sendFeedback(false)}
            title={t('mb.not_useful')} aria-label={t('mb.not_useful')}
          ><Icon name="thumbsDown" size={13} /></button>
          <button
            class="messagebubble-button-background-28"
            title={t('inc.report')} aria-label={t('inc.report')}
            onClick={async () => {
              // P52: registro LOCAL y opt-in; solo un resumen corto y el hash del contexto (nunca el texto completo)
              const r = await fetch('/api/incidents', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ tipo: 'calidad', resumen: (content() || '').slice(0, 200), herramienta: '',
                                       contexto: (content() || '') }) }).catch(() => null)
              r && r.ok ? toast.success(t('inc.saved')) : toast.error(r && r.status === 403 ? t('inc.disabled') : t('mb.fb_error'))

            }}
          ><Icon name="flag" size={13} /></button>

          <button
            class="messagebubble-button-background-27"
            onClick={async () => {
              const r = await saveTextFile(`andromeda-respuesta-${Date.now()}.md`, content(),
                                           'text/markdown;charset=utf-8')
              r.ok ? toast.success(t('mb.saved_to_downloads')) : toast.error(t('mb.save_error'))

            }}
            title={t('mb.dl_md')}
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
          </button>
          <button class="msg-origin-btn messagebubble-button-background-29" aria-expanded={showOrigin()} onClick={() => setShowOrigin(v => !v)}
            >{t('mb.origin')}</button>
          <span class="messagebubble-span-position-30">
            <button
              class="messagebubble-button-background-27"
              onClick={() => setDocMenu(v => !v)}
              title={t('mb.export_doc')}
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" class="messagebubble-svg-vertical-align-4"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>{t('mb.export')}
            </button>
            <Show when={docMenu()}>
              <div
                class="messagebubble-div-position-31"
                onClick={() => setDocMenu(false)}
              />
              <div class="messagebubble-div-position-32">
                <For each={[['docx','Word (.docx)'],['pdf','PDF (.pdf)'],['xlsx','Excel (.xlsx)']]}>
                  {([fmt, label]) => (
                    <button
                      class="messagebubble-button-display-33"
                      onMouseEnter={e => e.currentTarget.style.background = 'var(--hover-surface)'}
                      onMouseLeave={e => e.currentTarget.style.background = 'none'}
                      onClick={() => { exportDocument(fmt); setDocMenu(false) }}
                    >{label}</button>
                  )}
                </For>
              </div>
            </Show>
          </span>
        </Show>
      </div>
      <Show when={showOrigin() && !isUser()}>
        <dl class="msg-origin" aria-label={t('mb.origin')}>
          <For each={lineageRows(meta())} fallback={<dd>{t('mb.origin_none')}</dd>}>{(r) => (<><dt>{t(`mb.origin_${r.key}`)}</dt><dd>{r.value}</dd></>)}</For>
        </dl>
      </Show>
    </div>
  )
}
