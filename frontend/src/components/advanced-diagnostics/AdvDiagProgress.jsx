/**
 * ADV-DIAG · Progreso global de la prueba de modelos, junto a Incógnito (temporal, se quita antes de publicar la 1.2).
 * Solo aparece mientras hay una prueba en marcha (y unos segundos al terminar). Al pulsarla se abre un panel con el estado; se abre y
 * se cierra con escala + opacidad desde la esquina, como los popovers de macOS. Consulta /api/advdiag/progress cada 1,5 s.
 */
import Icon from '../Icon.jsx'
import { attachPanel } from '../../services/panel16.js'
import { createEffect, createMemo, createUniqueId, createSignal, onCleanup, onMount, Show } from 'solid-js'
import axios from 'axios'
import { ta } from './i18n.js'
import { advEnabled } from './AdvancedDiagnosticsToggle.jsx'
import { advGo } from './nav.js'
import './advanced.css'

export default function AdvDiagProgress() {
  const [p, setP] = createSignal(null)
  const [open, setOpen] = createSignal(false)
  const [closing, setClosing] = createSignal(false)
  const heading=createUniqueId()
  const shown=createMemo(()=>!!p())
  let button, panel, closingTimer, t, alive = true, lingerUntil = 0
  const tick = async () => {
    if (advEnabled() && document.visibilityState === 'visible') {
      try {
        const r = (await axios.get('/api/advdiag/progress')).data
        if (r.running) lingerUntil = Date.now() + 8000
        else if (r.ended && Date.now() / 1000 - r.ended < 8) lingerUntil = Math.max(lingerUntil, (r.ended + 8) * 1000)
        setP(r.running || Date.now() < lingerUntil ? r : null)
      } catch { /* se conserva el último dato */ }
    } else if (!advEnabled()) setP(null)
    if (alive) t = setTimeout(tick, 1500)
  }
  const close = () => {
    if (!open() || closing()) return
    setClosing(true)
    closingTimer = setTimeout(() => { setOpen(false); setClosing(false) }, 180)
  }
  onMount(tick)
  createEffect(() => {
    if (!shown()) { setOpen(false); return }
    if (open()) onCleanup(attachPanel(button, panel, close, {placement:'bottom-end'}))
  })
  onCleanup(() => { alive = false; clearTimeout(t); clearTimeout(closingTimer) })
  const pct = () => (p()?.total ? Math.round((100 * (p().done || 0)) / p().total) : 0)
  const eta = () => { const s = p()?.eta_s; return s == null ? '—' : s < 60 ? `${Math.round(s)} s` : `${Math.round(s / 60)} min` }
  const cancel = async () => { try { await axios.post(`/api/advdiag/tests/${p().run_id}/cancel`) } catch { /* el siguiente sondeo muestra el estado */ } }
  return (
    <Show when={p()}>
      <div class="adv-pg">
        <button ref={button} class="adv-pg-btn" classList={{ done: !p().running }} aria-haspopup="dialog" aria-expanded={open()} onClick={() => (open() ? close() : setOpen(true))}
          title={ta('pg_title')}>
          <span class="adv-pg-track"><span class="adv-pg-fill" classList={{ live: p().running }} style={{ width: `${p().running ? pct() : 100}%` }} /></span>
          <span class="adv-pg-txt">{p().running ? `${pct()} %` : ta('st_' + (p().state || 'COMPLETED'))}</span>
        </button>
        <Show when={open()}>
          <div class="adv-pg-pop" classList={{ closing: closing() }} role="dialog" ref={panel} aria-labelledby={heading} tabindex="-1">
            <div class="adv-pg-head"><b id={heading}>{ta('pg_title')}</b><span class="adv-muted">{p().running ? ta('st_RUNNING') : ta('st_' + (p().state || 'COMPLETED'))}</span></div>
            <div class="adv-bar"><i style={{ width: `${p().running ? pct() : 100}%` }} /></div>
            <dl class="adv-kv">
              <dt>{ta('progress_lbl')}</dt><dd>{ta('progress', { done: p().done || 0, total: p().total || 0 })}</dd>
              <dt>{ta('model')}</dt><dd>{p().model || '—'}</dd>
              <dt>{ta('suite')}</dt><dd>{p().suite ? ta('suite_' + p().suite) : '—'}{p().case ? ` · ${p().case}` : ''}</dd>
              <dt>{ta('results')}</dt><dd>✓ {p().ok || 0} · ✗ {p().fail || 0} · <Icon name="warning" size={12} /> {p().errors || 0}</dd>
              <Show when={p().running}><dt>{ta('eta')}</dt><dd>{eta()}</dd></Show>
            </dl>
            <div class="adv-actions">
              <button class="btn btn-glass btn-xs" onClick={() => { advGo('tests', p().run_id); close() }}>{ta('view')}</button>
              <Show when={p().running}><button class="btn btn-ghost btn-xs" onClick={cancel}>{ta('cancel')}</button></Show>
            </div>
          </div>
        </Show>
      </div>
    </Show>
  )
}
