// P60: lista de tareas — solo lo que llegó por eventos task.updated.
import { For } from 'solid-js'
import { t } from '../stores/i18n.js'
import { checklist } from '../services/activity.js'

const ICONO = { completed: '✓', in_progress: '◐', pending: '○', failed: '✕', cancelled: '–' }

export default function TaskChecklist(props) {
  return (
    <ul class="task-checklist" aria-label={t('act.tasks')}>
      <For each={checklist(props.state)}>{(it) => (
        <li data-status={it.status}><span aria-hidden="true">{ICONO[it.status] || '○'}</span> {it.title}
          <span class="sr-only"> — {t('act.st.' + (ICONO[it.status] ? it.status : 'pending'))}</span></li>)}
      </For>
    </ul>
  )
}
