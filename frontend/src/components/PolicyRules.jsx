/** PolicyRules.jsx — Ajustes → Seguridad: reglas en tus palabras (NEW-43) y compromisos con terceros (NEW-42).
 * Reglas: se escribe una frase, el servidor la TRADUCE de forma determinista y se enseña la traducción, los conflictos y ejemplos;
 * solo se activa la traducción que se ve (huella). Compromisos: plantillas con límites (destinatarios, importe máximo) que se
 * aprueban una vez, y el registro de decisiones (sin texto en claro). Lo aplica el motor de permisos, nunca el modelo. */
import { createSignal, onMount, Show, For } from 'solid-js'
import { t } from '../stores/i18n.js'
import Dropdown from './Dropdown.jsx'
import { StateEmpty } from './State.jsx'
import { canActivate, activateBody, templateBody, templateProblem, COMMIT_KINDS } from '../services/policyrules.js'

const J = { 'Content-Type': 'application/json' }
const get = async (u) => { try { const r = await fetch(u); return r.ok ? await r.json() : null } catch { return null } }
const send = async (u, method, body) => {
  try {
    const r = await fetch(u, { method, headers: J, body: body === undefined ? undefined : JSON.stringify(body) })
    const d = await r.json().catch(() => ({}))
    return { ok: r.ok, d }
  } catch { return { ok: false, d: {} } }
}
const hora = (ts) => { try { return new Date(ts * 1000).toLocaleString() } catch { return '' } }

export default function PolicyRules() {
  const [texto, setTexto] = createSignal('')
  const [comp, setComp] = createSignal(null)
  const [reglas, setReglas] = createSignal([])
  const [com, setCom] = createSignal(null)
  const [err, setErr] = createSignal('')
  const [form, setForm] = createSignal({ name: '', kind: 'quote', tools: '', recipients: '', max_amount: '', currency: 'EUR' })
  const [confirmTpl, setConfirmTpl] = createSignal(null)

  const cargar = async () => {
    const [r, c] = await Promise.all([get('/api/rules'), get('/api/commitments?limit=30')])
    setReglas(r?.rules || []); setCom(c)
  }
  onMount(cargar)

  const traducir = async () => {
    setErr('')
    const { ok, d } = await send('/api/rules/compile', 'POST', { text: texto() })
    setComp(ok ? d : null)
    if (!ok) setErr(d.message || d.detail || t('rules.error'))
  }
  const activar = async () => {
    const c = comp()
    if (!canActivate(c)) return
    const { ok, d } = await send('/api/rules', 'POST', activateBody(c))
    if (!ok) { setErr(d.message || d.detail || t('rules.error')); return }
    setComp(null); setTexto(''); cargar()
  }
  const alternar = async (r) => { await send(`/api/rules/${r.id}`, 'PATCH', { enabled: !r.enabled }); cargar() }
  const quitar = async (r) => { await send(`/api/rules/${r.id}`, 'DELETE'); cargar() }

  const campo = (k) => (e) => setForm({ ...form(), [k]: e.currentTarget.value })
  const prepararPlantilla = () => {
    const b = templateBody(form())
    const p = templateProblem(b)
    setErr(p ? t(p) : '')
    if (!p) setConfirmTpl(b)
  }
  const guardarPlantilla = async () => {
    const { ok, d } = await send('/api/commitments/templates', 'POST', confirmTpl())
    if (!ok) setErr(d.message || d.detail || t('rules.error'))
    setConfirmTpl(null); cargar()
  }
  const quitarPlantilla = async (tp) => { await send(`/api/commitments/templates/${tp.id}`, 'DELETE'); cargar() }
  const kinds = () => COMMIT_KINDS.map((k) => ({ id: k, label: t('commit.kind_' + k) }))

  return (
    <div class="prl" data-testid="policy-rules">
      <h4 class="section-title sec-h">{t('rules.title')}</h4>
      <div class="sheet-card">
        <p class="section-sub">{t('rules.desc')}</p>
        <div class="prl-input">
          <input class="input" data-testid="rules-text" maxlength="400" aria-label={t('rules.title')} placeholder={t('rules.placeholder')}
            value={texto()} onInput={(e) => { setTexto(e.currentTarget.value); setComp(null) }}
            onKeyDown={(e) => { if (e.key === 'Enter' && texto().trim()) traducir() }} />
          <button class="btn btn-glass" data-testid="rules-compile" disabled={!texto().trim()} onClick={traducir}>{t('rules.compile')}</button>
        </div>
        <Show when={comp()}>
          <Show when={comp().ok} fallback={<p class="prl-clarify" role="alert" data-testid="rules-clarify">{t('rules.clarify')}: {comp().clarify}</p>}>
            <div class="prl-out" data-testid="rules-translation">
              <span class="prl-label">{t('rules.translation')}</span>
              <b>{comp().translation}</b>
              <details><summary>JSON</summary><div class="disclosure-grid"><div><pre class="ag-detail">{JSON.stringify(comp().rule, null, 2)}</pre></div></div></details>
              <Show when={comp().conflicts?.length}>
                <ul class="prl-conflicts" role="alert"><For each={comp().conflicts}>{(c) => <li>{c}</li>}</For></ul>
              </Show>
              <Show when={comp().warnings?.length}>
                <ul class="prl-warn"><For each={comp().warnings}>{(w) => <li>{w}</li>}</For></ul>
              </Show>
              <Show when={comp().examples?.length}>
                <span class="prl-label">{t('rules.examples')}</span>
                <ul class="prl-examples"><For each={comp().examples}>{(x) => (
                  <li><code>{x.tool}</code> · {x.applies_now ? t('rules.example_applies') : t('rules.example_not')}</li>
                )}</For></ul>
              </Show>
              <div class="sheet-actions">
                <button class="btn btn-glass" onClick={() => setComp(null)}>{t('common.cancel')}</button>
                <button class="btn btn-primary" data-testid="rules-activate" disabled={!canActivate(comp())} onClick={activar}>{t('common.activate')}</button>
              </div>
            </div>
          </Show>
        </Show>
        <Show when={reglas().length} fallback={<StateEmpty inline title={t('rules.none')} />}>
          <For each={reglas()}>{(r) => (
            <div class="sec-row sec-set" data-testid="rules-item">
              <div class="sec-set-text"><b>{r.text}</b><small>{r.translation}</small></div>
              <Show when={r.enabled}><span class="sec-pill on">{t('sec.st_on')}</span></Show>
              <button class="sp-undo" onClick={() => alternar(r)}>{r.enabled ? t('common.deactivate') : t('common.activate')}</button>
              <button class="sp-undo" onClick={() => quitar(r)}>{t('common.delete')}</button>
            </div>
          )}</For>
        </Show>
      </div>

      <h4 class="section-title sec-h">{t('commit.title')}</h4>
      <div class="sheet-card">
        <p class="section-sub">{t('commit.desc')}</p>
        <Show when={com()?.templates?.length} fallback={<StateEmpty inline title={t('commit.templates_none')} />}>
          <For each={com().templates}>{(tp) => (
            <div class="sec-row sec-set" data-testid="commit-template">
              <div class="sec-set-text"><b>{tp.name} · {t('commit.kind_' + tp.kind)}</b>
                <small>{tp.allowed_recipients.join(', ')}{tp.max_amount !== null ? ` · ≤ ${tp.max_amount} ${tp.currency || ''}` : ''} · {tp.tools.join(', ')}</small></div>
              <button class="sp-undo" onClick={() => quitarPlantilla(tp)}>{t('common.delete')}</button>
            </div>
          )}</For>
        </Show>
        <div class="prl-form">
          <input class="input" aria-label={t('commit.tpl_name')} placeholder={t('commit.tpl_name')} value={form().name} onInput={campo('name')} />
          <Dropdown ariaLabel={t('commit.title')} value={form().kind} options={kinds()} onPick={(v) => setForm({ ...form(), kind: v })} />
          <input class="input" aria-label={t('commit.tpl_recipients')} placeholder={t('commit.tpl_recipients')} value={form().recipients} onInput={campo('recipients')} />
          <input class="input" aria-label={t('commit.tpl_max')} placeholder={t('commit.tpl_max')} inputmode="decimal" value={form().max_amount} onInput={campo('max_amount')} />
          <input class="input" aria-label={t('commit.amount') + ' (EUR, USD…)'} placeholder="EUR" maxlength="8" value={form().currency} onInput={campo('currency')} />
          <input class="input" aria-label={t('commit.tpl_tools')} placeholder={t('commit.tpl_tools')} value={form().tools} onInput={campo('tools')} />
          <button class="btn btn-glass" data-testid="commit-tpl-add" onClick={prepararPlantilla}>{t('commit.tpl_add')}</button>
        </div>
        <Show when={confirmTpl()}>
          <div class="sec-confirm" role="alertdialog" aria-label={t('commit.tpl_confirm')}>
            <span>{t('commit.tpl_confirm')}: <b>{t('commit.kind_' + confirmTpl().kind)}</b> · {confirmTpl().allowed_recipients.join(', ')}
              {confirmTpl().max_amount !== null ? ` · ≤ ${confirmTpl().max_amount} ${confirmTpl().currency}` : ''}</span>
            <div class="sheet-actions">
              <button class="btn btn-glass" onClick={() => setConfirmTpl(null)}>{t('common.cancel')}</button>
              <button class="btn btn-primary" data-testid="commit-tpl-confirm" onClick={guardarPlantilla}>{t('commit.tpl_add')}</button>
            </div>
          </div>
        </Show>
        <span class="prl-label">{t('commit.log')}</span>
        <Show when={com()?.log?.filter((x) => x.decision).length} fallback={<StateEmpty inline title={t('commit.log_none')} />}>
          <table class="pv-table">
            <tbody><For each={com().log.filter((x) => x.decision).slice().reverse()}>{(x) => (
              <tr><td>{hora(x.ts)}</td><td><code>{x.tool || '—'}</code></td><td>{t('commit.kind_' + (x.kind || 'send'))}</td>
                <td>{x.amount !== null && x.amount !== undefined ? `${x.amount} ${x.currency || ''}` : '—'}</td>
                <td><span class={`sec-pill ${x.decision === 'approved' || x.decision === 'template' ? 'on' : x.decision === 'denied' ? 'off' : 'warn'}`}>{t('commit.dec_' + x.decision)}</span></td></tr>
            )}</For></tbody>
          </table>
        </Show>
      </div>
      <Show when={err()}><p class="sec-err" role="alert">{err()}</p></Show>
    </div>
  )
}
