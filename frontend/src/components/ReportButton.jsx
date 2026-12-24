/** ReportButton.jsx — «Exportar» de Analíticas: informe del periodo en PDF, Word o Excel. Lo genera Andromeda en este equipo. */
import { Show, createSignal } from 'solid-js'
import Icon from './Icon.jsx'
import ItemMenu from './ItemMenu.jsx'
import { toast } from './Toaster.jsx'
import { isDesktopApp, saveBlobFile } from '../services/download.js'
import { lang, t } from '../stores/i18n.js'

const FORMATS = [['pdf', 'PDF'], ['docx', 'Word'], ['xlsx', 'Excel']]

export default function ReportButton(props) {
  const [menu, setMenu] = createSignal(null)
  const [busy, setBusy] = createSignal(false)

  async function save(format) {
    setBusy(true)
    try {
      const r = await fetch('/api/metrics/report', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ range: props.range, format, lang: lang(), save: isDesktopApp() }) })
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      if (!isDesktopApp()) {
        const name = /filename="([^"]+)"/.exec(r.headers.get('content-disposition') || '')?.[1] || `andromeda.${format}`
        const saved = await saveBlobFile(name, await r.blob())
        if (!saved.ok) throw new Error(saved.error)
      }
      toast.success(t('dg.saved'))
    } catch { toast.error(t('an.export_failed')) } finally { setBusy(false) }
  }

  return (
    <>
      <button class="an-export" aria-label={t('desk.export')} aria-haspopup="menu" aria-expanded={!!menu()} aria-busy={busy()} disabled={busy()}
        onClick={e => setMenu(menu() ? null : e.currentTarget)}>
        <Show when={!busy()} fallback={<span class="an-spin" aria-hidden="true" />}><Icon name="download" size={15} /></Show>
        <span>{t('desk.export')}</span>
      </button>
      <Show when={menu()}>
        <ItemMenu anchor={menu()} label={t('desk.export')} placement="bottom-end" items={FORMATS.map(([id, label]) => ({ id, label }))}
          onPick={save} onClose={() => setMenu(null)} />
      </Show>
    </>
  )
}
