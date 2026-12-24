/**
 * PromptLibrary.jsx — Biblioteca de prompts en una ventana sobre el chat.
 * El contenido (catálogo y prompts propios) es PromptCatalog, el mismo de Configuración.
 */
import { Portal } from 'solid-js/web'
import { lazy, onCleanup, onMount, Suspense } from 'solid-js'
import { t } from '../stores/i18n.js'
// PERF: el catálogo (≈70 kB con sus 4 traducciones) se carga al abrir la biblioteca, no al arrancar.
const PromptCatalog = lazy(() => import('./PromptCatalog.jsx'))

export default function PromptLibrary(props) {
  const onKey = (e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); props.onClose() } }
  onMount(() => window.addEventListener('keydown', onKey, true))
  onCleanup(() => window.removeEventListener('keydown', onKey, true))
  return (
    <Portal>
      <div class="settings-overlay" onClick={() => props.onClose()}>
        <div class="settings-modal plib-modal" role="dialog" aria-modal="true" aria-label={t('ui2.prompt_lib')} onClick={e => e.stopPropagation()}>
          <button class="cfg-close" aria-label={t('common.close')} title={t('common.close')} onClick={() => props.onClose()}>
            <svg width="16" height="16" viewBox="0 0 16 16"><path d="M2 2 L14 14 M14 2 L2 14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
          </button>
          <Suspense fallback={null}><PromptCatalog title={t('ui2.prompt_lib')} autofocus onUse={(body) => { props.onSelect?.(body); props.onClose() }} /></Suspense>
        </div>
      </div>
    </Portal>
  )
}
