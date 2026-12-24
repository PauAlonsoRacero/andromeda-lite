// P70: autoridad efectiva de la ejecución (solo lectura). Se carga al desplegar; reabrir reconstruye desde el backend.
import { createSignal, For, Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { getRunInspector } from '../services/api.js'
import { rows, sandboxRow } from '../services/inspector.js'

export default function RunInspector(props) {
  const [data, setData] = createSignal(null)
  const [err, setErr] = createSignal(false)
  const load = (e) => {
    if (!e.currentTarget.open || !props.runId) return
    getRunInspector(props.runId).then((d) => { setData(d); setErr(false) }).catch(() => setErr(true))
  }
  return (
    <details class="run-inspector" onToggle={load}>
      <summary>{t('insp.title')}</summary><div class="disclosure-grid"><div>
      <Show when={err()}><p role="alert">{t('insp.unavailable')}</p></Show>
      <Show when={data()}>
        <ul aria-label={t('insp.title')}>
          <For each={rows(data().current)}>{(r) => (
            <li data-state={r.state}><span aria-hidden="true">{r.icon} </span>{t('insp.c.' + r.cls)}: {t('insp.s.' + r.state)}
              <Show when={r.reason}><span class="muted"> · {r.reason}</span></Show></li>)}
          </For>
          <li data-state={sandboxRow(data().current).state}>
            <span aria-hidden="true">{sandboxRow(data().current).icon} </span>{t('insp.sandbox')}: {sandboxRow(data().current).kind}
            <span class="muted"> · {sandboxRow(data().current).reason}</span></li>
        </ul>
        <Show when={(data().changes || []).length}>
          <p>{t('insp.changes')}: {data().changes.join(' · ')}</p>
        </Show>
      </Show>
    </div></div></details>
  )
}
