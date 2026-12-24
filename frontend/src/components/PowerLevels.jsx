import OrbitIcon from './OrbitIcon.jsx'
import ModelSheet from './ModelSheet.jsx'
/**
 * PowerLevels.jsx — UX-012: «Configuración de LLM». El modelo de cada nivel de Potencia, filtrado por los tiers que el
 * nivel admite (rápido = T1, máximo = T4…). El backend valida (422 con motivo); aquí solo se ofrece lo permitido.
 */
import { createSignal, createResource, For, Show } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { LEVELS, optionsFor, reasonKey, tiersText } from '../services/powerlevels.js'

const LEVEL_KEY = { low: 'ux.power.low', mid: 'ux.power.mid', high: 'ux.power.high', ultra: 'ux.power.ultra' }

export default function PowerLevels(props) {
  const [data, { refetch }] = createResource(() => props.specId, async (id) => (await axios.get(`/api/power/levels/${encodeURIComponent(id)}`)).data)
  const [busy, setBusy] = createSignal('')
  const [err, setErr] = createSignal({})

  async function choose(lv, model) {
    setBusy(lv); setErr(e => ({ ...e, [lv]: '' }))
    try {
      if (model) await axios.put(`/api/power/levels/${encodeURIComponent(props.specId)}/${lv}`, { model })
      else await axios.delete(`/api/power/levels/${encodeURIComponent(props.specId)}/${lv}`)
      await refetch()
    } catch (e) {
      const r = e?.response?.data?.reason
      setErr(x => ({ ...x, [lv]: t(reasonKey(r)) }))
    } finally { setBusy('') }
  }

  return (
    <Show when={data()?.levels}>
      <section class="card power-levels" aria-labelledby="pl-title">
        <div class="power-pack-title" id="pl-title">{t('ux.power.title')}</div>
        <div class="power-pack-sub">{t('ux.power.sub')}</div>
        <div class="pl-rows">
          <For each={LEVELS}>{(lv) => {
            const L = () => data().levels[lv] || {}
            return (
              <div class="pl-row">
                <label class="pl-name" for={`pl-${lv}`}><OrbitIcon level={lv} /> {t(LEVEL_KEY[lv])} <span class="pl-tiers">{tiersText(L().allowed_tiers)}</span></label>
                <select id={`pl-${lv}`} disabled={busy() === lv} value={L().manual ? (L().model || '') : ''}
                  onChange={(e) => choose(lv, e.currentTarget.value)}>
                  <For each={optionsFor(L())}>{(o) => (
                    <option value={o.value}>{o.auto ? `${t('ux.power.auto')}${L().model && !L().manual ? ` · ${L().model}` : ''}` : o.label}</option>
                  )}</For>
                </select>
                <Show when={L().model}><ModelSheet item={{name:L().model}}/></Show>
                <Show when={!(L().candidates || []).length}><span class="pl-hint">{t('ux.power.none')}</span></Show>
                <Show when={err()[lv]}><span class="pl-err" role="alert">{err()[lv]}</span></Show>
              </div>
            )
          }}</For>
        </div>
      </section>
    </Show>
  )
}
