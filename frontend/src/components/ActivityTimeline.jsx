// P60: cronología desplegable — herramientas y permisos con duración observada (nunca estimada).
import { For, Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { timeline } from '../services/activity.js'

export default function ActivityTimeline(props) {
  return (
    <details class="activity-timeline">
      <summary>{t('act.timeline')} ({timeline(props.state).length})</summary><div class="disclosure-grid"><div>
      <ol>
        <For each={timeline(props.state)}>{(e) => (
          <li data-state={e.state}>{e.kind === 'approval' ? '⏸ ' : ''}{e.title}
            <Show when={e.ms != null}><span> · {e.ms} ms</span></Show>
            <Show when={e.error}><span> · {e.error}</span></Show>
          </li>)}
        </For>
      </ol>
    </div></div></details>
  )
}
