/**
 * ProgressSteps.jsx — Progreso navegable (Fase 4.1) con raíl de líneas conectoras estilo macOS.
 * Todo viene de `stores/progress.js` (derivado del registro de eventos). Claves = step_id; el store se reconcilia por id para no
 * recrear el DOM (sin parpadeo ni pérdida de scroll). Animación de salto con Web Animations API; `prefers-reduced-motion` = solo resaltado.
 *
 * Diseño (ui12.css):
 *  · cada paso es un nodo de 18 px; entre nodos baja una línea: verde si el paso está hecho, verde → acento si lleva al paso activo,
 *    gris si aún no se ha recorrido. Hechos = verde, activo = acento (con un anillo que late), pendientes = gris.
 *  · el botón «Ir» (abrir la página del paso) aparece a la derecha del paso al pasar el puntero, al enfocarlo o al seleccionarlo.
 */
import { For, Show, createEffect, createSignal, on, onCleanup } from 'solid-js'
import { createStore, reconcile } from 'solid-js/store'
import { progress, cut, view, backToLive, selectedStep, rewindTo } from '../stores/progress.js'
import { countLabel, railPath, railDuration, railPlan, segmentState, ST } from '../services/progress.js'
import { t } from '../stores/i18n.js'
import Icon from './Icon'
import { exactGroups as groupSteps, groupLabel, loadOpenGroups, toggleOpenGroup } from '../services/stepgroups.js'

// UX-007: la geometría del raíl vive en el CSS (.sp-list: --rail-x, --rail-y); el salto animado la lee de ahí.
const railVar = (el, name, dflt) => { const v = parseFloat(getComputedStyle(el).getPropertyValue(name)); return Number.isFinite(v) ? v : dflt }

const G = (p) => <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{p.children}</svg>
// Glifo dentro del nodo; «en curso» y «pendiente» no llevan (el nodo se dibuja con CSS)
const GLYPH = {
  [ST.DONE]: () => <G><polyline points="5 12.5 10 17.5 19 7"/></G>,
  [ST.FAIL]: () => <G><line x1="7" y1="7" x2="17" y2="17"/><line x1="17" y1="7" x2="7" y2="17"/></G>,
  [ST.SKIP]: () => <G><line x1="6" y1="12" x2="18" y2="12"/></G>,
  [ST.INT]: () => <G><line x1="9.5" y1="7" x2="9.5" y2="17"/><line x1="14.5" y1="7" x2="14.5" y2="17"/></G>,
  [ST.WAIT]: () => <G><line x1="12" y1="6" x2="12" y2="13"/><circle cx="12" cy="17.5" r=".6"/></G>,
  [ST.NORESP]: () => <G><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .9-1 1.7"/><circle cx="12" cy="17.5" r=".6"/></G>,
  [ST.CAN]: () => <G><line x1="7" y1="17" x2="17" y2="7"/></G>,
}
const reduced = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches

export default function ProgressSteps() {
  const [st, setSt] = createStore({ steps: [], actions: [] })
  createEffect(() => setSt('actions', reconcile((progress().actions || []).filter(a => !view().readOnly || a.firstSeq <= cut()), { key: 'id' })))
  const [confirming, setConfirming] = createSignal(false)
  let box, listEl, anim = null, prevSel = null
  createEffect(() => setSt('steps', reconcile(progress().steps, { key: 'id' })))

  const v = view
  // UX-007: pasos consecutivos del mismo tipo y objetivo en una fila «… ×n»; el estado plegado se guarda por sesión.
  // Se reconcilia por id (como los pasos) para no recrear el DOM en cada evento.
  const [gs, setGs] = createStore({ list: [] })
  createEffect(() => setGs('list', reconcile(groupSteps(st.steps), { key: 'id' })))
  const groups = () => gs.list
  const nextOf = (it) => st.steps[idxOf(it.id) + 1]
  const [openG, setOpenG] = createSignal(loadOpenGroups())
  const toggleG = (id) => setOpenG(toggleOpenGroup(openG(), id))
  const idxOf = (id) => st.steps.findIndex(s => s.id === id)
  const el = (id) => listEl?.querySelector(`[data-step="${CSS.escape(id)}"]`)

  function cancelAnim() { try { anim?.cancel() } catch { /* ya terminó */ } anim?.__svg?.remove?.(); anim = null }
  function jump(fromId, toId) {
    cancelAnim()
    const a = el(fromId), b = el(toId)
    const plan = railPlan({ fromIdx: idxOf(fromId), toIdx: idxOf(toId), mounted: !!(a && b), reducedMotion: reduced() })
    if (b) { b.scrollIntoView?.({ block: 'nearest', behavior: reduced() ? 'auto' : 'smooth' }); b.classList.add('flash'); setTimeout(() => b.classList.remove('flash'), 600) }
    if (!plan.rail || !a || !b || !listEl.animate) return
    const base = listEl.getBoundingClientRect()
    const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect()
    const rx = railVar(listEl, '--rail-x', 19), ry = railVar(listEl, '--rail-y', 17)
    const from = { x: rx, y: ra.top - base.top + listEl.scrollTop + ry }, to = { x: rx, y: rb.top - base.top + listEl.scrollTop + ry }
    const d = railPath(from, to, 6)
    if (!d) return
    const NS = 'http://www.w3.org/2000/svg'
    const svg = document.createElementNS(NS, 'svg'); svg.setAttribute('class', 'sp-rail-svg'); svg.setAttribute('aria-hidden', 'true')
    svg.style.height = `${listEl.scrollHeight}px`
    const path = document.createElementNS(NS, 'path'); path.setAttribute('d', d); path.setAttribute('pathLength', '1'); path.setAttribute('fill', 'none')
    svg.appendChild(path); listEl.appendChild(svg)
    const dur = railDuration(Math.abs(to.y - from.y))
    anim = path.animate([{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }], { duration: dur, easing: 'cubic-bezier(.2,.8,.2,1)', fill: 'forwards' })
    anim.__svg = svg
    anim.onfinish = () => { svg.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 120, fill: 'forwards' }).onfinish = () => svg.remove() }
  }
  // salto cuando cambia el paso seleccionado (por el usuario o porque el vivo avanza); cancela y reinicia si se pulsa otro a mitad
  createEffect(on(() => v().selectedId, (id) => { if (prevSel && id && id !== prevSel) jump(prevSel, id); prevSel = id; setConfirming(false) }, { defer: true }))
  onCleanup(cancelAnim)
  // el listado sigue al paso en vivo (auto-scroll) salvo que el usuario esté consultando otro
  createEffect(() => { const id = v().liveId; if (id && !v().readOnly) el(id)?.scrollIntoView?.({ block: 'nearest', behavior: reduced() ? 'auto' : 'smooth' }) })

  function onKey(e) {
    // UX-007: las flechas recorren las filas VISIBLES (grupos plegados y pasos); Enter/Espacio los activa (botones nativos)
    const rows = [...(listEl?.querySelectorAll('button[data-group]') || [])]
    if (!rows.length) return
    const cur = Math.max(0, rows.indexOf(document.activeElement))
    let n = null
    if (e.key === 'ArrowDown') n = Math.min(rows.length - 1, cur + 1)
    else if (e.key === 'ArrowUp') n = Math.max(0, cur - 1)
    else if (e.key === 'Home') n = 0
    else if (e.key === 'End') n = rows.length - 1
    if (e.key === 'Escape' && v().readOnly) { e.preventDefault(); backToLive(); return }
    if (n === null) return
    e.preventDefault()
    queueMicrotask(() => rows[n].focus())
  }

  const titleOf = g => g.summary ? `${stLabel(g)} · ${g.count}` : groupLabel(g)
  const stLabel = (s) => t(`side.st_${s.status}`)
  const doRestore = async () => { const s = selectedStep(); if (s) { await rewindTo(s.closeSeq ?? progress().seq); setConfirming(false) } }

  // Una fila de paso (antes, el cuerpo del bucle). `next` = paso siguiente en la lista completa, para el tramo del raíl.
  const Row = (props) => {
    const s = props.s
    const seg = () => segmentState(s, props.next)
    return (
                <li class={`sp-it ${s.status}${v().selectedId === s.id ? ' sel' : ''}${v().liveId === s.id ? ' live' : ''}${(s.href || s.file) ? ' has-go' : ''}${seg() ? ` seg-${seg()}` : ''}`}>
                  <div class="sp-step-row" data-step={s.id} aria-current={v().selectedId === s.id ? 'step' : undefined} title={s.text}>
                    <span class="sp-ic" aria-hidden="true">{GLYPH[s.status]?.()}</span>
                    <span class="sp-it-txt">{s.text}</span>
                    <span class="sp-it-meta">
                      <span class="sp-it-st">{stLabel(s)}</span>
                      <Show when={s.attempt > 1}><span class="sp-badge">{t('side.attempt').replace('{n}', s.attempt)}</span></Show>
                      <Show when={s.sinActividad}><span class="sp-badge" title={t('side.no_activity_d')}>{t('side.no_activity')}</span></Show>
                    </span>
                  </div>
                </li>
    )
  }

  return (
    <Show when={progress().visible}>
      <div class="sp-prog" ref={box}>
        <div class="sp-prog-head">
          <span class="sp-prog-count">{countLabel(progress())}</span>
          <Show when={progress().auto}><span class="sp-badge" title={t('side.auto_d')}>{t('side.auto')}</span></Show>
          <Show when={progress().finish && progress().finish !== 'running'}><span class="sp-badge" role="status">{t(`side.finish_${progress().finish}`)}</span></Show>
        </div>
        <Show when={progress().hiddenBefore > 0}><div class="sp-hidden">{t('side.hidden_steps').replace('{n}', progress().hiddenBefore)}</div></Show>
        <Show when={progress().needsYou}>
          <button class="sp-needs" onClick={backToLive}><Icon name="hourglass" /> {t('side.needs_you')}</button>
        </Show>
        <div class="sp-listwrap">
          <ol class="sp-list" ref={listEl} onKeyDown={onKey} aria-label={t('side.progress')}>
            <For each={groups()}>{(g) => {
              return (
                <Show when={g.items.length > 1} fallback={<Row s={g.items[0]} next={nextOf(g.items[0])} />}>
                  {/* UX-007: fila agrupada; el chevron la despliega y muestra cada intento (estado guardado por sesión) */}
                  <li class={`sp-it sp-grp ${g.failed ? 'fallido' : g.items[g.items.length - 1].status}${g.incident ? ' incident' : ''}${openG().has(g.id) ? ' open' : ''}`}
                      data-testid="progress-group">
                    <button type="button" data-group={g.id} aria-expanded={openG().has(g.id) ? 'true' : 'false'}
                            title={titleOf(g)} onClick={() => toggleG(g.id)}>
                      <span class="sp-ic" aria-hidden="true">{GLYPH[g.failed ? ST.FAIL : g.items[g.items.length - 1].status]?.()}</span>
                      <span class="sp-it-txt">{titleOf(g)}</span>
                      <span class="sp-it-meta">
                        <Show when={g.incident}><span class="sp-badge sp-incident" title={t('side.incident_d')}>
                          <Icon name="warning" size={11} /> {t('side.incident').replace('{n}', g.failures)}</span></Show>
                        <span class="sp-it-st">{stLabel({ status: g.failed ? ST.FAIL : g.items[g.items.length - 1].status })}</span>
                        <svg class="sp-chev" width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6"
                             stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
                      </span>
                    </button>
                  </li>
                  <Show when={openG().has(g.id)}>
                    <For each={g.items}>{(it) => <Row s={it} next={nextOf(it)} />}</For>
                  </Show>
                </Show>
              )
            }}</For>
          </ol>
        </div>
        <Show when={st.actions.length}>
          <details class="action-log18" open>
            <summary>{t('ag.steps')} · {st.actions.length}</summary><div class="disclosure-grid"><div>
            <ol class="sp-steps">
              <For each={st.actions}>{action =>
                <li class={`sp-step ${action.status}`}>
                  <span class="sp-dot" aria-hidden="true"/>
                  <span class="sp-step-text">{action.text}</span>
                </li>}
              </For>
            </ol>
          </div></div></details>
        </Show>
        <Show when={progress().hiddenAfter > 0}><div class="sp-hidden">{t('side.hidden_steps').replace('{n}', progress().hiddenAfter)}</div></Show>
        <Show when={progress().superseded?.length}>
          <details class="sp-sup"><summary>{t('side.superseded').replace('{n}', progress().superseded.length)}</summary><div class="disclosure-grid"><div>
            <ul><For each={progress().superseded}>{(h) => <li>{h.text}</li>}</For></ul></div></div></details>
        </Show>
        <Show when={v().readOnly}>
          <div class="sp-ro" role="status">
            <span>{t('side.state_at')}</span>
            <Show when={v().newCount > 0}><span class="sp-new">{t('side.new_steps').replace('{n}', v().newCount)}</span></Show>
            <div class="sp-ro-actions">
              <button class="sp-undo" onClick={backToLive}>{v().backLabel === 'live' ? t('side.back_live') : t('side.go_end')}</button>
              <Show when={!confirming()} fallback={
                <span class="sp-confirm">{t('side.restore_confirm')} <button class="sp-undo" onClick={doRestore}>{t('side.yes')}</button> <button class="sp-undo" onClick={() => setConfirming(false)}>{t('side.no')}</button></span>}>
                <button class="sp-undo" onClick={() => setConfirming(true)}>{t('side.restore')}</button>
              </Show>
            </div>
          </div>
        </Show>
      </div>
    </Show>
  )
}
