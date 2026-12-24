/** SchedulesDialog.jsx — tareas programadas en su propia ventana. Se abre desde la paleta (Cmd/Ctrl+K); las de un
 * proyecto se crean desde su fila «Programado». Antes era un apartado de Configuración. */
import { onCleanup, onMount } from 'solid-js'
import { t } from '../stores/i18n.js'
import SchedulesPanel from './SchedulesPanel.jsx'
import '../styles/settingsFold.css'

export default function SchedulesDialog(props) {
  let box
  const before = document.activeElement
  const onKey = (e) => {
    if (e.key === 'Escape' && !document.querySelector('dialog[open]')) { e.preventDefault(); e.stopPropagation(); props.onClose() }
  }
  onMount(() => { box.focus({ preventScroll: true }); window.addEventListener('keydown', onKey, true) })
  onCleanup(() => { window.removeEventListener('keydown', onKey, true); before?.isConnected && before.focus?.({ preventScroll: true }) })
  return (
    <div class="cfg-overlay" onClick={e => { if (e.target === e.currentTarget) props.onClose() }}>
      <div class="cfg-modal sch-modal" role="dialog" aria-modal="true" aria-label={t('sch.title')} tabindex="-1" ref={box}>
        <button class="cfg-close" aria-label={t('common.close')} title={t('common.close')} onClick={() => props.onClose()}>
          <svg width="16" height="16" viewBox="0 0 16 16"><path d="M2 2 L14 14 M14 2 L2 14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
        </button>
        <div class="sch-modal-in"><SchedulesPanel /></div>
      </div>
    </div>
  )
}
