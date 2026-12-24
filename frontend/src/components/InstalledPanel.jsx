/**
 * InstalledPanel.jsx — AD4 IN-07: pantalla de lo instalado. Por extensión: tokens siempre activos (coste por petición del índice de skills),
 * tokens bajo demanda, último uso medido y acciones: desactivar (ruta existente) o ver el plan de desinstalación (dry-run de install_tx;
 * no desinstala nada). «Medir» compara con el prompt inicial real. Textos con `tp` (diccionario `pmn` bajo demanda).
 */
import { createSignal, createResource, Show, For } from 'solid-js'
import { tp } from '../services/pmnText.js'
import { fetchInstalled, viewRows, usageState, fmtTokens, savings, verifyReduction, uninstallPlan, setEnabled } from '../services/installed.js'

export default function InstalledPanel() {
  const [rep, { refetch }] = createResource(fetchInstalled)
  const [onlyUnused, setOnlyUnused] = createSignal(false)
  const [note, setNote] = createSignal({})
  const rows = () => viewRows(rep(), { onlyUnused: onlyUnused() })
  const say = (id, v) => setNote({ ...note(), [id]: v })

  const toggle = async (r) => {
    const ok = await setEnabled(r.id, !r.enabled)
    say(r.id, ok ? '' : tp('pmn.ins_err'))
    await refetch()
  }
  const measure = async (r) => {
    const v = await verifyReduction(r.id)
    say(r.id, v ? `${tp('pmn.ins_measured')}: −${v.reduction} ${tp('pmn.ins_tokens')} (${v.matches ? tp('pmn.ins_matches') : tp('pmn.ins_differs')})` : tp('pmn.ins_err'))
  }
  const plan = async (r) => {
    const p = await uninstallPlan(r.install_id || r.id)
    say(r.id, !p ? tp('pmn.ins_err') : p.available ? JSON.stringify(p.plan).slice(0, 400) : tp('pmn.ins_plan_off'))
  }
  const last = (r) => {
    const s = usageState(r, rep()?.unused_days)
    if (s === 'unknown') return tp('pmn.ins_unknown')
    if (r.last_used == null) return tp('pmn.ins_never')
    return `${tp('pmn.ins_ago')} ${r.days_since_use} ${tp('pmn.ins_days')}`
  }

  return (
    <div class="ah-card ins-box">
      <div class="ins-head">
        <strong>{tp('pmn.ins_title')}</strong>
        <span class="muted">{tp('pmn.ins_total')}: {fmtTokens(rep()?.total_always_tokens)}</span>
        <label style="margin-left:auto"><input type="checkbox" checked={onlyUnused()} onChange={(e) => setOnlyUnused(e.currentTarget.checked)} /> {tp('pmn.ins_only_unused')}</label>
      </div>
      <Show when={rep()} fallback={<p class="muted">{rep.loading ? tp('pmn.ins_loading') : tp('pmn.ins_err')}</p>}>
        <p class="muted ins-basis">{tp('pmn.ins_basis')}{rep().usage_known ? '' : ` · ${tp('pmn.ins_no_usage')}`}</p>
        <Show when={onlyUnused() && rows().length}><p class="muted">{tp('pmn.ins_save')}: {fmtTokens(savings(rows()))} {tp('pmn.ins_tokens')}</p></Show>
        <Show when={rows().length} fallback={<p class="muted">{tp('pmn.ins_none')}</p>}>
          <table class="ins-table">
            <thead><tr style="text-align:left;color:#9aa3b2">
              <th>{tp('pmn.ins_col_name')}</th><th>{tp('pmn.ins_col_always')}</th><th>{tp('pmn.ins_col_ondemand')}</th><th>{tp('pmn.ins_col_last')}</th><th>{tp('pmn.ins_col_actions')}</th>
            </tr></thead>
            <tbody>
              <For each={rows()}>{(r) => (
                <tr style="border-top:1px solid #232733">
                  <td>{r.name || r.id}<Show when={!r.enabled}> <em class="muted">({tp('pmn.ins_off')})</em></Show></td>
                  <td title={r.tokens_mcp == null ? '' : `MCP: ${r.tokens_mcp}`}>{r.enabled ? fmtTokens(r.tokens_always) : `0 (${fmtTokens(r.tokens_if_enabled)})`}</td>
                  <td>{fmtTokens(r.tokens_on_demand)}</td>
                  <td>{last(r)}<Show when={usageState(r, rep().unused_days) === 'unused'}> · <b>{tp('pmn.ins_unused')}</b></Show></td>
                  <td style="white-space:nowrap">
                    <button class="btn btn-glass btn-xs" onClick={() => toggle(r)}>{r.enabled ? tp('pmn.ins_disable') : tp('pmn.ins_enable')}</button>{' '}
                    <button class="btn btn-glass btn-xs" onClick={() => measure(r)}>{tp('pmn.ins_measure')}</button>
                    <Show when={r.removable}>{' '}<button class="btn btn-glass btn-xs" onClick={() => plan(r)}>{tp('pmn.ins_plan')}</button></Show>
                    <Show when={note()[r.id]}><div class="muted ins-note">{note()[r.id]}</div></Show>
                  </td>
                </tr>
              )}</For>
            </tbody>
          </table>
        </Show>
      </Show>
    </div>
  )
}
