import { For, Show, createResource } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'

export default function DiagnosticGate(props) {
  const [state, {refetch}] = createResource(async () => {
    try {
      const d = (await axios.get('/api/diagnostics')).data
      if (d.available === true) return { full: true }
      return (await axios.get('/api/health/setup')).data
    } catch { return { failed: true } }
  })
  return <Show when={state()}>{data =>
    <Show when={data().full} fallback={
      <section class="panel-page basic-health">
        <header class="health-head">
          <h1 class="section-title">{t('dg.basic')}</h1>
          <button class="btn btn-glass" disabled={state.loading} onClick={() => refetch()}>{t('dg.refresh')}</button>
        </header>
        <p class="section-sub">{t(data().failed ? 'err.generic' : 'dg.restricted')}</p>
        <section class="card health-card">
          <h2>{t('dg.state')}</h2>
          <div class="basic-check">Ollama
            <span role="status" style={{color:data().ollama_reachable ? 'var(--green)' : 'var(--red)'}}>
              {data().ollama_reachable == null ? t('err.generic') : data().ollama_reachable ? '✓' : '✕'}
            </span>
          </div>
        </section>
        <Show when={data().installed_models}>{models =>
          <section class="card health-card basic-models">
            <h2>{t('mx.sys.models')} · {models().length}</h2>
            <For each={models()}>{name => <div>{name}</div>}</For>
          </section>}
        </Show>
      </section>}>{props.children}</Show>
  }</Show>
}
