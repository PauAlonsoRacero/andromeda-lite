/** DockWindow.jsx — PANE-01: contenido de una ventana externa (`/?dock=terminal|browser|files[&term=id]`): solo el panel, a pantalla completa. */
import { Match, Switch, lazy } from 'solid-js'
import { t } from '../stores/i18n.js'
import { TABS } from '../services/dock.js'

const TerminalPanel = lazy(() => import('./TerminalPanel.jsx'))
const BrowserPanel = lazy(() => import('./BrowserPanel.jsx'))
const FilesPanel = lazy(() => import('./FilesPanel.jsx'))

export default function DockWindow() {
  const q = new URLSearchParams(location.search)
  const tab = TABS.includes(q.get('dock')) ? q.get('dock') : 'terminal'
  const term = /^[0-9a-f]{12}$/.test(q.get('term') || '') ? q.get('term') : ''
  return (
    <div class="dock-window" data-dock-window={tab}>
      <header class="dock-head"><span class="dock-tab on">{t('pane.tab_' + tab)}</span></header>
      <div class="dock-body">
        <Switch>
          <Match when={tab === 'terminal'}><TerminalPanel initial={term} /></Match>
          <Match when={tab === 'browser'}><BrowserPanel /></Match>
          <Match when={tab === 'files'}><FilesPanel /></Match>
        </Switch>
      </div>
    </div>
  )
}
