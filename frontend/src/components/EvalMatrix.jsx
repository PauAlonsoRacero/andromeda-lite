import { toast } from './Toaster.jsx'
/**
 * EvalMatrix.jsx — Matriz de evaluación casos × ejecuciones (MLOps fase 5).
 * Responde «¿qué cambio rompió algo?»: marca con ↓ los casos que pasaban en la ejecución anterior y ahora fallan.
 * Los informes se importan desde el JSON de `eval/quality_eval.py --json`; solo se guardan ids, categorías y notas.
 */
import { For, Show, createResource, createSignal } from 'solid-js'
import axios from 'axios'
import { cellView, runSummary, groupByCategory, parseReport } from '../widgets/evalmatrix.js'
import CopyImageButton from './CopyImageButton.jsx'
import { t } from '../stores/i18n.js'

const COLOR = { pass: 'var(--green)', fail: 'var(--red)', unjudged: 'var(--text-3)', none: 'var(--text-3)' }

export default function EvalMatrix() {
  const [data, { refetch }] = createResource(async () => {
    try { return (await axios.get('/api/metrics/eval')).data } catch { return null }
  })
  const [msg, setMsg] = createSignal('')
  let fileRef

  async function pick(e) {
    const f = e.currentTarget.files?.[0]
    e.currentTarget.value = ''
    if (!f) return
    const p = parseReport(await f.text())
    if (p.error) { setMsg(t(`mx.ev.err_${p.error}`)); return }
    try {
      await axios.post('/api/metrics/eval/import', { report: p.report, label: f.name.replace(/\.json$/i, '') })
      setMsg(''); toast.success(t('mx.ev.imported')); refetch()
    } catch (err) { setMsg(err?.response?.data?.detail || t('mx.error')) }
  }
  async function remove(id) {
    try { await axios.delete(`/api/metrics/eval/${id}`); refetch() } catch { setMsg(t('mx.error')) }
  }

  const runs = () => data()?.runs || []
  const nRegs = () => data()?.regressions?.length || 0
  return (
    <section class="mx-card mx-l" aria-label={t('mx.ev.title')}>
      <header class="mx-head">
        <h3 class="mx-title">{t('mx.ev.title')}</h3>
        <span data-no-export>
          <button class="mx-link" onClick={() => fileRef.click()}>{t('mx.ev.import')}</button>
          <input ref={fileRef} type="file" accept="application/json,.json" hidden onChange={pick} aria-label={t('mx.ev.import')} />
        </span>
      </header>
      <div class="sr-only" role="status" aria-live="polite">{msg()}</div>
      <Show when={msg()}><p class="mx-note" style="margin:0 0 8px" aria-hidden="true">{msg()}</p></Show>
      <Show when={data()} fallback={<div class="mx-empty">{data.loading ? '' : t('mx.error')}</div>}>
        <Show when={runs().length} fallback={<div class="mx-empty">{t('mx.ev.none')}</div>}>
          <p class={nRegs() ? 'q-warn' : 'mx-note'} role="status" style={nRegs() ? '' : 'margin:0 0 8px'}>
            {nRegs() ? t('mx.ev.regs').replace('{n}', String(nRegs())) : t('mx.ev.noregs')}
          </p>
          <div class="mx-tablewrap">
            <table class="ev-table">
              <caption class="sr-only">{t('mx.ev.title')}</caption>
              <thead>
                <tr>
                  <th scope="col">{t('mx.ev.case')}</th>
                  <For each={runs()}>{(r) => {
                    const s = runSummary(r)
                    return (
                      <th scope="col" class="ev-run">
                        <div class="ev-label" title={s.label}>{s.label}</div>
                        <div class="ev-rate">{s.rate == null ? '—' : `${s.rate} %`}<span class="sr-only"> {t('mx.ev.pass_rate')}</span></div>
                        <Show when={s.unjudged}><div class="ev-un">{t('mx.ev.unjudged').replace('{n}', String(s.unjudged))}</div></Show>
                        <button class="mx-link ev-del" data-no-export onClick={() => remove(r.id)} aria-label={`${t('mx.ev.remove')} ${s.label}`}>×</button>
                      </th>
                    )
                  }}</For>
                </tr>
              </thead>
              <For each={groupByCategory(data().cases)}>{(g) => (
                <tbody>
                  <tr class="ev-cat"><th scope="rowgroup" colspan={runs().length + 1}>{g.category || '—'}</th></tr>
                  <For each={g.cases}>{(c) => (
                    <tr>
                      <th scope="row" class="ev-id">{c.id}</th>
                      <For each={c.row}>{(cell) => {
                        const v = cellView(cell)
                        return (
                          <td class={`ev-cell ev-${v.state}`} style={`color:${COLOR[v.state]}`}
                            aria-label={v.state === 'none' ? t('mx.ev.absent') : `${t(`mx.ev.s_${v.state}`)} ${v.text}${v.regression ? ' · ' + t('mx.ev.regression') : ''}`}>
                            <span aria-hidden="true">{v.mark} {v.text}</span>
                          </td>
                        )
                      }}</For>
                    </tr>
                  )}</For>
                </tbody>
              )}</For>
            </table>
          </div>
          <p class="mx-note" style="margin:8px 0 0">{t('mx.ev.note').replace('{pass}', String(data().pass_at))}</p>
          <div class="mx-foot"><span /><CopyImageButton /></div>
        </Show>
      </Show>
    </section>
  )
}
