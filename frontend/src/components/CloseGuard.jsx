/** CloseGuard.jsx — PMN-020: cerrar la ventana con trabajo vivo (runs o aprobaciones pendientes) PREGUNTA en vez de cerrar a ciegas.
 * desktop.py llama a `window.__andromedaClose()`; aquí se consulta /api/runs/active-summary (la política vive en el backend:
 * desktop/lifecycle.py). Cerrar NUNCA concede ni resuelve aprobaciones. Sin verificar en macOS/Windows reales. */
import { createSignal, For, Show, onMount, onCleanup } from 'solid-js'
import { t } from '../stores/i18n.js'
import { tp } from '../services/pmnText.js'
const CHOICE_KEY = { checkpoint_and_quit: 'pmn.close_checkpoint', cancel_and_quit: 'pmn.close_cancel' }
import { format } from '../services/announce.js'

const nativeClose = () => { try { window.pywebview?.api?.close_now?.() } catch { /* sin puente */ } }

export default function CloseGuard() {
  const [info, setInfo] = createSignal(null)
  let first
  const ask = async () => {
    try {
      const r = await fetch('/api/runs/active-summary')
      const s = r.ok ? await r.json() : { action: 'quit' }
      if (s.action === 'prompt' || s.action === 'keep_open') setInfo(s)
      else nativeClose()
    } catch { nativeClose() }                         // sin backend no hay trabajo que proteger
  }
  const choose = async (choice) => {
    if (choice === 'keep_open') { setInfo(null); return }
    try {
      await fetch('/api/runs/shutdown', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ choice }) })
    } catch { /* el cierre sigue: al volver, recover_after_restart marca lo vivo como interrumpido */ }
    nativeClose()
  }
  onMount(() => { window.__andromedaClose = ask })
  onCleanup(() => { if (window.__andromedaClose === ask) delete window.__andromedaClose })
  const onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); setInfo(null) } }
  return (
    <Show when={info()}>
      <div class="sheet-overlay" onKeyDown={onKey}>
        <div class="sheet pmn-close" role="alertdialog" aria-modal="true" aria-labelledby="pmn-close-t" aria-describedby="pmn-close-d" data-testid="pmn-close">
          <h2 class="sheet-title" id="pmn-close-t">{t('pmn.close_title')}</h2>
          <p class="sheet-sub" id="pmn-close-d">{format(tp('pmn.close_body'), { jobs: info().jobs, approvals: info().approvals_pending })}</p>
          <div class="pmn-close-actions">
            <button class="btn btn-primary" ref={(el) => { first = el; queueMicrotask(() => first?.focus()) }} onClick={() => choose('keep_open')}>{t('pmn.close_keep')}</button>
            <For each={(info().choices || []).filter((c) => c !== 'keep_open')}>{(c) => (
              <button class="btn btn-glass" onClick={() => choose(c)}>{t(CHOICE_KEY[c] || 'pmn.close_keep')}</button>
            )}</For>
          </div>
        </div>
      </div>
    </Show>
  )
}
