/**
 * SidePanel.jsx — Tarjeta flotante a la derecha: Progreso · Salidas · Usado en esta sesión.
 *
 * Se abre con el botón de archivo de la barra superior. Estética macOS: tarjeta
 * redondeada con vidrio, secciones plegables y filas con icono. No tapa el chat
 * (sin fondo oscuro) y se cierra con la X o con Escape.
 */
import { createStore, reconcile } from 'solid-js/store'
import { createSignal, createEffect, createMemo, For, Show, onCleanup, onMount, on } from 'solid-js'
import { appMode } from '../stores/appMode.js'
import { sidePanelOpen, closeSidePanel, toggleSidePanel, session, refreshSession, used, stepLabel, livePlan, liveProgress, sidePanelPinned, togglePin, msgOutputs } from '../stores/sidepanel.js'
import { chatState } from '../stores/chat.js'
import { DUR } from '../services/motion.js'
import { openPreview } from '../stores/preview.js'
import { convPlace } from '../stores/place.js'
import { rawUrl } from '../services/outputActions.js'
import { t } from '../stores/i18n.js'
import ProgressSteps from './ProgressSteps.jsx'
import UsedMenu from './UsedMenu.jsx'
import ProjectRuns from './ProjectRuns.jsx'
import { streamSteps } from '../stores/chat.js'
import { events, progress, outputs as evOutputs, usedRows, useProgressSync, liveMsg, setProgressLabels } from '../stores/progress.js'

const Ico = (p) => (
  <svg width={p.size || 15} height={p.size || 15} viewBox="0 0 24 24" fill="none" stroke="currentColor"
       stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{p.children}</svg>
)
const STATUS_ICON = {
  done: () => <Ico><circle cx="12" cy="12" r="9"/><polyline points="8 12.5 11 15.5 16 9"/></Ico>,
  in_progress: () => <Ico><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></Ico>,
  pending: () => <Ico><circle cx="12" cy="12" r="9"/></Ico>,
}
const USED_ICON = {
  uploads: () => <Ico><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></Ico>,
  docs: () => <Ico><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><polyline points="14 3 14 9 20 9"/></Ico>,
  memory: () => <Ico><path d="M12 3a6 6 0 0 0-6 6c0 2.2 1.2 3.7 2.2 4.8.6.7.8 1.2.8 2.2h6c0-1 .2-1.5.8-2.2 1-1.1 2.2-2.6 2.2-4.8a6 6 0 0 0-6-6z"/><line x1="9.5" y1="19" x2="14.5" y2="19"/></Ico>,
  web: () => <Ico><circle cx="12" cy="12" r="9"/><line x1="3" y1="12" x2="21" y2="12"/><path d="M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></Ico>,
  tools: () => <Ico><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.4 2.4-2.6-.6-.6-2.6z"/></Ico>,
  project: () => <Ico><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></Ico>,
  skill: () => <Ico><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></Ico>,
}
const ext = (p) => (p.split('.').pop() || '').toUpperCase().slice(0, 5)
const name = (p) => p.split('/').pop()

const FileIco = (p) => <Ico size={p.size || 15}><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><polyline points="14 3 14 9 20 9"/></Ico>

// Vista previa real en las miniaturas de «Salidas»: imágenes tal cual y las primeras líneas de los archivos de texto (una sola lectura por archivo)
const PEEK_IMG = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg']
const PEEK_TXT = ['txt', 'md', 'html', 'htm', 'css', 'js', 'jsx', 'ts', 'tsx', 'json', 'py', 'csv', 'xml', 'yaml', 'yml', 'sql', 'sh']

const rawOf = (path) => rawUrl({ path, ...convPlace() })
function Peek(props) {
  const e = () => (props.ext || '').toLowerCase()
  const [txt, setTxt] = createSignal(null)
  createEffect(() => {
    const version = props.version
    if (!PEEK_TXT.includes(e()) || !version) return
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    fetch(rawOf(props.path), {signal: controller.signal}).then(async r => {
      if (!r.ok || !r.body) return ''
      const reader = r.body.getReader()
      try {
        const { value } = await reader.read()
        return new TextDecoder().decode(value?.subarray(0, 4096))
      } finally { await reader.cancel() }
    }).then(x => {
      const clean = ['html', 'htm', 'xml'].includes(e()) ? x.replace(/<(style|script)[\s\S]*?<\/\1>/gi, ' ').replace(/<[^>]+>/g, ' ').replace(/[ \t]+/g, ' ').replace(/\n\s*\n+/g, '\n') : x
      const s = clean.trim().slice(0, 420); if (!controller.signal.aborted) setTxt(s)
    }).catch(() => {})
  })
  return (
    <Show when={PEEK_IMG.includes(e()) || txt()} fallback={props.children}>
      <Show when={PEEK_IMG.includes(e())} fallback={<pre class="sp-peek-txt" aria-hidden="true">{txt()}</pre>}>
        <img class="sp-peek-img" src={rawOf(props.path)} alt="" loading="lazy" />
      </Show>
    </Show>
  )
}

export default function SidePanel(props) {

  useProgressSync(sidePanelOpen)
  createEffect(() => setProgressLabels({ read: t('side.l_read'), web: t('side.l_web'), write: t('side.l_write'), memory: t('side.l_memory'), skill: t('side.l_skill'), output: t('side.l_output'), other: t('side.l_other'),
    v_read: t('side.v_read'), v_search: t('side.v_search'), v_open: t('side.v_open'), v_write: t('side.v_write'), v_output: t('side.v_output'), v_memory: t('side.v_memory'),
    v_memw: t('side.v_memw'), v_memf: t('side.v_memf'), v_skill: t('side.v_skill'), v_tool: t('side.v_tool'), think: t('side.l_think') }))
  const fromLog = () => events().length > 0 && (progress().visible || evOutputs().length > 0 || events().some(e => ['file_read', 'web_fetch', 'memory_inject', 'skill_load'].includes(e.type)))
  const [closedW, setClosedW] = createSignal(0)
  let measEl

  // Se refresca al abrir y cuando termina/empieza una respuesta (el botón «Paso x de y» se mantiene fresco aunque esté cerrado).
  createEffect(() => { sidePanelOpen(); chatState.isStreaming; refreshSession(props.incognito?.()) })
  // Esc cierra primero el menú de «Usado» si está abierto (captura: se mira antes de que el menú se cierre a sí mismo); después el panel
  const onKey = (e) => { if (e.key === 'Escape' && sidePanelOpen() && !document.querySelector('.sp-menu')) closeSidePanel() }
  document.addEventListener('keydown', onKey, true)
  onCleanup(() => document.removeEventListener('keydown', onKey, true))

  // Pasos: SOLO lo que ocurre de verdad. El plan que escribe el modelo (update_plan) o, si no hay plan, las acciones reales del registro de
  // eventos (leer, buscar, escribir, memoria…). Antes se fabricaban tres pasos fijos («Entender», «Buscar en la web», «Escribir») y un «2 de 3» falso.
  const EMPTY = { plan: [], progress: { done: 0, total: 0, current: null } }
  const chatPhases = createMemo(() => {
    if (chatState.isStreaming) return streamSteps()
    const reply = chatState.messages.findLast(m => m.role === 'assistant')
    return reply?.metadata?.chat_steps || []
  })
  const view = createMemo(() => {
    if (livePlan().length && !chatPhases().length) return { plan: livePlan(), progress: liveProgress() }
    const plan = chatPhases().map(s => ({ text: s.label || t('phase.' + s.phase),
      status: s.t1 == null ? 'in_progress' : 'done' }))
    return plan.length ? { plan, progress: EMPTY.progress, phases: true } : EMPTY
  })
  const label = createMemo(() => {
    if (view().phases && chatState.isStreaming) return view().plan.at(-1)?.text || null
    if (view().plan.length && !view().phases) { const p = view().progress; return p.current || p.done ? stepLabel(p, t('side.step')) : null }
    if (fromLog() && progress().visible) {
      const p = progress(), live = p.steps.findIndex(s => s.status === 'en_curso' || s.status === 'esperando' || s.status === 'sin_respuesta')
      return stepLabel({ done: p.counts.done, total: p.stepCount, current: live >= 0 ? p.all.indexOf(p.steps[live]) + 1 : null }, t('side.step'))
    }
    return null
  })

  // Ancho del botón cerrado: se mide en un clon invisible (siempre en estado «cerrado»), así no queda desfasado al cambiar la etiqueta
  // ni al cerrar el panel (antes volvía a un ancho viejo y el botón quedaba descuadrado).
  const measure = () => { if (measEl) { const w = Math.ceil(measEl.getBoundingClientRect().width); if (w && w !== closedW()) setClosedW(w) } }
  onMount(() => { measure(); document.fonts?.ready?.then(measure) })
  createEffect(() => { label(); t('side.open'); queueMicrotask(measure) })

  // Abrir / cerrar / fijar / soltar = UN solo movimiento. Un efecto observa (abierto, fijado) y, ya con el DOM en su estado final,
  // anima la caja de la isla (top/right/width/height/radio) desde donde estaba hasta donde queda, y a la vez el relleno derecho de <main>
  // para que el chat ceda o recupere el ancho al mismo ritmo (misma duración y curva). Durante el movimiento se apagan las transiciones CSS
  // propias de la isla (si no, se sumaban a esta animación y se veía en dos tiempos) y el cuerpo conserva su ancho final (sin reajustar el texto).
  let islandEl
  let lastBox = null, lastPad = null, boxAnim = null, padAnim = null, flipTimer = 0
  const EASE = 'cubic-bezier(.4, 0, .15, 1)'   // misma curva que la transmutación de tema (liquid.css): arranque y final suaves, sin «latigazo»
  const FLIP_MS = DUR.slow + 260
  const boxOf = () => { const r = islandEl.getBoundingClientRect(), p = islandEl.offsetParent.getBoundingClientRect(); return { top: r.top - p.top, right: p.right - r.right, width: r.width, height: r.height } }
  const padOf = (el) => parseFloat(getComputedStyle(el).paddingRight) || 0
  const radiusOf = () => getComputedStyle(islandEl).borderTopLeftRadius
  onMount(() => {
    lastBox = { ...boxOf(), radius: radiusOf() }; lastPad = padOf(islandEl.parentElement)
    // Mientras no hay movimiento en curso se mantiene al día la última caja conocida (el panel flotante crece con su contenido)
    const ro = new ResizeObserver(() => { if (!boxAnim) lastBox = { ...boxOf(), radius: radiusOf() } })
    ro.observe(islandEl); onCleanup(() => ro.disconnect())
  })
  // Los componentes de dentro (miniaturas, títulos, botones) también viajan de su sitio anterior al nuevo al fijar/soltar (FLIP): se toma una
  // foto de sus posiciones justo antes de cambiar y, ya con el DOM final, cada uno anima la diferencia (las miniaturas, también su tamaño).
  let innerSnap = null, innerAnims = []
  const INNER = '.sp-body > *:not(.sp-thumbs), .sp-thumbs > *'
  const innerRects = () => {
    const body = islandEl?.querySelector('.sp-body'); if (!body) return null
    const o = body.getBoundingClientRect(), m = new Map()
    islandEl.querySelectorAll(INNER).forEach((el) => { const r = el.getBoundingClientRect(); m.set(el, { x: r.left - o.left, y: r.top - o.top, w: r.width, h: r.height, big: !!el.parentElement?.classList.contains('sp-thumbs') }) })
    return m
  }
  createEffect(on(() => [sidePanelOpen(), sidePanelPinned()], () => {
    if (!islandEl || !lastBox) return
    innerAnims.forEach((a) => a.cancel()); innerAnims = []
    const main = islandEl.parentElement
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    // Lo primero: apagar las transiciones CSS de la isla, antes de medir nada (si no, la medida del estado final sale contaminada por ellas)
    islandEl.classList.add('flipping')
    // «desde»: si había un movimiento a medias, la caja y el relleno actuales (animados); si no, los últimos conocidos
    const fromBox = boxAnim ? boxOf() : lastBox
    const fromPad = padAnim ? padOf(main) : lastPad
    const fromRadius = boxAnim ? radiusOf() : (lastBox.radius || radiusOf())
    boxAnim?.cancel(); padAnim?.cancel(); boxAnim = padAnim = null
    const toBox = boxOf(), toPad = padOf(main), toRadius = radiusOf()
    lastBox = { ...toBox, radius: toRadius }; lastPad = toPad
    const same = (a, b) => Math.abs(a - b) < 0.5
    if (reduce || !islandEl.animate || (same(fromBox.top, toBox.top) && same(fromBox.right, toBox.right) && same(fromBox.width, toBox.width) && same(fromBox.height, toBox.height) && same(fromPad, toPad))) { islandEl.classList.remove('flipping', 'flip-run'); return }
    const snap = innerSnap; innerSnap = null
    let toInner = null
    if (snap && sidePanelOpen()) { islandEl.style.setProperty('--sp-bw', `${Math.ceil(toBox.width)}px`); toInner = innerRects() }   // el cuerpo ya con su ancho final: así se miden las posiciones de destino
    else islandEl.style.setProperty('--sp-bw', `${Math.ceil(Math.max(fromBox.width, toBox.width))}px`)
    const px = (b, r) => ({ top: `${b.top}px`, right: `${b.right}px`, width: `${b.width}px`, height: `${b.height}px`, borderRadius: r })
    islandEl.classList.add('flip-run')   // ya medido el estado final: ahora el contenido se queda a la vista mientras la caja se encoge
    const opts = { duration: FLIP_MS, easing: EASE }
    boxAnim = islandEl.animate([px(fromBox, fromRadius), px(toBox, toRadius)], opts)
    if (!same(fromPad, toPad)) {
      // Al terminar se suelta la referencia: si no, el siguiente cambio creía que seguía «a medias» y medía el relleno ya final
      // (por eso al soltar el panel el chat volvía de golpe en vez de animarse como al fijarlo).
      const pa = main.animate([{ paddingRight: `${fromPad}px` }, { paddingRight: `${toPad}px` }], opts)
      padAnim = pa
      pa.onfinish = pa.oncancel = () => { if (padAnim === pa) padAnim = null }
    }
    if (snap && toInner) toInner.forEach((to, el) => {
      const from = snap.get(el); if (!from) return
      const dx = from.x - to.x, dy = from.y - to.y, dw = from.w - to.w, dh = from.h - to.h
      if (Math.abs(dx) < .5 && Math.abs(dy) < .5 && Math.abs(dw) < .5 && Math.abs(dh) < .5) return
      const a = { transform: `translate(${dx}px, ${dy}px)` }, b = { transform: 'translate(0, 0)' }
      if (to.big) { a.width = `${from.w}px`; a.height = `${from.h}px`; b.width = `${to.w}px`; b.height = `${to.h}px` }
      innerAnims.push(el.animate([a, b], opts))
    })
    const mine = boxAnim
    mine.onfinish = mine.oncancel = () => { if (boxAnim === mine) { boxAnim = null; islandEl.classList.remove('flip-run'); requestAnimationFrame(() => { if (!boxAnim) islandEl.classList.remove('flipping') }); lastBox = { ...boxOf(), radius: radiusOf() } } }
  }, { defer: true }))
  function pin() { if (sidePanelOpen()) innerSnap = innerRects(); togglePin() }

  // «Usado»: etiqueta a la izquierda, detalle a la derecha (como el panel de Claude).
  const usedRow = (u) => ({
    uploads: [t('side.uploads'), (u.first || '') + (u.count > 1 ? ` +${u.count - (u.first ? 1 : 0)}` : '')],
    docs: [t('side.docs'), (u.first ? u.first.split('/').pop() : '') + (u.count > 1 ? ` +${u.count - 1}` : '')],
    memory: [t('side.memory'), `${t('side.read')} · ${u.count}`],
    web: [t('side.web'), (u.first || '') + (u.count > 1 ? ` +${u.count - (u.first ? 1 : 0)}` : '')],
    project: [t('side.project'), u.name || t('hist.project')], tools: [t('side.tools'), String(u.count)], skill: [t('side.skill'), u.name],
  }[u.kind])

  // Salidas: lo que la IA escribió (mensajes) + puntos de control del servidor + registro de eventos, sin repetir rutas
  const allOutputs = createMemo(() => {
    const seen = new Set(), out = []
    const add = (path, extra = {}) => { if (!path || seen.has(path)) return; seen.add(path); out.push({ path, name: name(path), ext: ext(path), ...extra }) }
    for (const o of msgOutputs()) add(o.path, { version: o.version })
    for (const o of fromLog() ? evOutputs() : []) add(o.path || o.name, { version: o.version })
    for (const cp of session().outputs) for (const f of cp.files) add(f.path, { op: f.op })
    return out
  })
  // Mantener las miniaturas montadas cuando cambia un paso ajeno al archivo.
  const [stableOutputs, setOutputs] = createStore({items: []})
  createEffect(() => setOutputs('items', reconcile(allOutputs(), {key: 'path'})))
  const logUsed = () => ['docs', 'web', 'memory', 'skills', 'folders'].some(k => usedRows()[k]?.count || (k === 'web' && usedRows().web?.searchCount))
  const rows = () => (logUsed() ? used().filter(u => ['uploads', 'project', 'tools'].includes(u.kind)) : used())
  const Row = (u) => { const [k, v] = usedRow(u); return (
    <div class="sp-used"><span class="sp-used-ico">{USED_ICON[u.kind]()}</span><span class="sp-used-k">{k}</span><span class="sp-used-v" title={v}>{v}</span></div>
  ) }

  return (
    <div ref={islandEl} class={`sp-island${sidePanelOpen() ? ' open' : ''}${sidePanelPinned() ? ' pinned' : ''}${appMode() === 'code' && !sidePanelOpen() ? ' in-code' : ''}`} style={closedW() ? { '--sp-closed': `${closedW()}px` } : undefined}>
      <span ref={measEl} class="sp-trigger sp-measure" aria-hidden="true">
        <span class="sp-head-txt"><span class="sp-lbl">{label() || t('side.progress')}</span></span>
        <span class="sp-head-ico"><FileIco /></span>
      </span>
      <div class="sp-headrow">
        <button class={`sp-trigger${sidePanelOpen() ? ' on' : ''}`} onClick={toggleSidePanel}
          aria-label={t('side.open')} aria-expanded={sidePanelOpen()} aria-controls="sp-body" title={t('side.open')}>
          <span class="sp-head-txt">
            <span class="sp-lbl sp-lbl-closed">{label() || t('side.progress')}</span>
            <span class="sp-lbl sp-lbl-open">{t('side.progress')}</span>
          </span>
          <span class="sp-head-ico">
            <span class="sp-ico-file"><FileIco /></span>
            <svg class="sp-ico-x" width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 3 L13 13 M13 3 L3 13" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>
          </span>
        </button>
        <button class={`sp-pin${sidePanelPinned() ? ' on' : ''}`} onClick={pin} tabindex={sidePanelOpen() ? 0 : -1}
          aria-pressed={sidePanelPinned()} aria-label={sidePanelPinned() ? t('side.unpin') : t('side.pin')} title={sidePanelPinned() ? t('side.unpin') : t('side.pin')}>
          {/* chincheta estilo SF Symbols «pin» / «pin.fill»: inclinada = suelta, derecha y rellena = fijada */}
          <svg class="sp-pin-ico" width="16" height="16" viewBox="0 0 16 16" fill={sidePanelPinned() ? 'currentColor' : 'none'} stroke="currentColor" stroke-width="1.3" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">
            <path d="M6.2 1.8h3.6M6.5 1.8l-.3 5.2C4.9 7.6 4.2 8.5 4.2 9.6h7.6c0-1.1-.7-2-2-2.6l-.3-5.2"/>
            <path d="M8 9.6v4.9" fill="none"/>
          </svg>
        </button>
      </div>
      <div class="sp-fold" id="sp-body" role="region" aria-label={t('side.title')} inert={!sidePanelOpen()}>
        <div class="sp-fold-in"><div class="sp-body">
          <Show when={chatState.isStreaming && (view().plan.length || fromLog())}>
            <progress class="sp-meter" aria-label={t('side.title')}
              max={view().progress.total || 1}
              attr:value={view().phases || !view().progress.total ? undefined : view().progress.done} />
          </Show>
          {/* Con la respuesta ya terminada, el plan real de la tarea (registro de eventos) manda sobre las fases «En ello…/Escribiendo…». */}
          <Show when={(!view().plan.length || (view().phases && !chatState.isStreaming)) && fromLog() && progress().visible} fallback={
            <Show when={view().plan.length} fallback={<p class="sp-empty">{t('side.no_steps')}</p>}><ol class="sp-steps" aria-live="polite">
              <For each={view().plan}>{(it) => (
                <li class={`sp-step ${it.status}`} aria-current={it.status === 'in_progress' ? 'step' : undefined}>
                  <span class="sp-dot" aria-hidden="true"/>
                  <span class="sp-step-text">{it.text}</span>
                </li>
              )}</For>
            </ol></Show>}>
            <ProgressSteps />
          </Show>
          <div class="sr-only" role="status" aria-live="polite">{liveMsg()}</div>

          <ProjectRuns />

          <Show when={allOutputs().length || session().outputs.length}>
          <h3 class="sp-h">{t('side.outputs')}</h3>
          <Show when={allOutputs().length} fallback={<p class="sp-empty">{t('side.no_outputs')}</p>}>
            <div class="sp-thumbs">
              <For each={stableOutputs.items}>{(o) => (
                <button class="sp-thumb" onClick={() => openPreview(o.path, convPlace().project || null, [], convPlace().folder)} title={o.path}>
                  <span class={`sp-thumb-art ext-${(o.ext || 'file').toLowerCase()}`}>
                    <Peek version={o.version || 1} path={o.path} ext={o.ext}><FileIco size={26} /></Peek>
                    <span class="sp-thumb-ext">{o.ext || t('side.file')}</span>
                    <Show when={o.version > 1}><span class="sp-badge sp-thumb-v" title={t('side.versions')}>v{o.version}</span></Show>
                  </span>
                  <span class="sp-thumb-name">{o.name}</span>
                </button>
              )}</For>
            </div>
          </Show>
          </Show>
          <h3 class="sp-h">{t('side.used')}</h3>
          <Show when={rows().length || logUsed()} fallback={<p class="sp-empty">{t('side.no_used')}</p>}>
            <For each={rows()}>{Row}</For>
            <Show when={logUsed()}><UsedMenu icons={USED_ICON} /></Show>
          </Show>
        </div></div>
      </div>
    </div>
  )
}
