import { toast } from './Toaster.jsx'
/**
 * SkillDrafts — Fase 4.4: skills sugeridas y «crear desde esta conversación».
 * Nada se guarda ni se activa sin aprobación explícita; el borrador es editable y se valida mecánicamente (en el servidor).
 */
import { createSignal, For, Show } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import { sessionId } from '../stores/progress.js'

const box = 'background:var(--inset-surface);border:1px solid var(--glass-border);border-radius:10px;padding:7px 10px;font-size:var(--fs-sm);color:var(--text-1)'

export default function SkillDrafts(props) {
  const [sugg, setSugg] = createSignal(null)
  const [q, setQ] = createSignal('')
  const [draft, setDraft] = createSignal(null)
  const [problems, setProblems] = createSignal([])
  const [ok, setOk] = createSignal(false)
  const [msg, setMsg] = createSignal('')

  async function suggest() {
    if (!q().trim()) return
    const r = await axios.post('/api/skills/suggest', { text: q(), conv: sessionId() })
    setSugg(r.data.suggestions || [])
  }
  async function dismiss(s, never) {
    await axios.post('/api/skills/suggest/dismiss', { id: s.id, conv: sessionId(), never })
    setSugg((sugg() || []).filter(x => x.id !== s.id))
  }
  async function startDraft() {
    const r = await axios.post('/api/skills/draft', { conv: sessionId() })
    setDraft(r.data); setProblems(r.data.problems || []); setOk(false); setMsg('')
  }
  async function check() {
    const d = draft()
    const r = await axios.post('/api/skills/draft/check', { name: d.name, description: d.description, body: d.body })
    setProblems(r.data.problems || [])
    return r.data.valid
  }
  async function save() {
    const d = draft()
    try {
      await axios.post('/api/skills/from-conversation', { name: d.name, description: d.description, body: d.body, approved: ok() })
      setDraft(null); setMsg(''); toast.success(t('skills.saved_conv')); props.onSaved?.()
    } catch (e) { setProblems(e.response?.data?.problems || [errorMessage(e)]) }
  }
  const upd = (k, v) => { setDraft({ ...draft(), [k]: v }); setOk(false) }

  return (
    <div data-testid="skill-drafts" style="margin-top:14px;border-top:1px solid var(--glass-border);padding-top:12px">
      <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
        <input aria-label={t('skills.sugg_ph')} placeholder={t('skills.sugg_ph')} value={q()} onInput={e => setQ(e.target.value)}
               onKeyDown={e => e.key === 'Enter' && suggest()} style={'flex:1;min-width:160px;' + box} />
        <button class="btn btn-glass" style="font-size:var(--fs-sm)" onClick={suggest}>{t('skills.sugg_btn')}</button>
        <button class="btn btn-ghost" style="font-size:var(--fs-sm)" onClick={startDraft}>{t('skills.from_conv')}</button>
      </div>
      <Show when={sugg() !== null}>
        <Show when={sugg().length} fallback={<div style="font-size:var(--fs-xs);color:var(--text-3);margin-top:6px">{t('skills.sugg_none')}</div>}>
          <div style="display:flex;flex-direction:column;gap:6px;margin-top:8px">
            <For each={sugg()}>{s => (
              <div class="card" style="padding:10px;display:flex;flex-direction:column;gap:6px">
                <b style="font-size:var(--fs-sm)">{s.name}</b>
                <span style="font-size:var(--fs-xs);color:var(--text-3)">{s.reason}</span>
                <div style="display:flex;gap:6px;flex-wrap:wrap">
                  <button class="btn btn-glass" style="font-size:var(--fs-xs)" onClick={() => props.onActivate?.(s)}>{t('skills.activate')}</button>
                  <button class="btn btn-ghost" style="font-size:var(--fs-xs)" onClick={() => dismiss(s, false)}>{t('skills.dismiss')}</button>
                  <button class="btn btn-ghost" style="font-size:var(--fs-xs)" onClick={() => dismiss(s, true)}>{t('skills.never')}</button>
                </div>
              </div>
            )}</For>
          </div>
        </Show>
      </Show>
      <Show when={msg()}><div role="status" style="font-size:var(--fs-xs);color:var(--text-3);margin-top:6px">{msg()}</div></Show>
      <Show when={draft()}>
        <div style="background:var(--bg-2);border-radius:14px;padding:12px;margin-top:10px;display:flex;flex-direction:column;gap:8px">
          <div style="font-size:var(--fs-xs);color:var(--text-3)">{t('skills.draft_note')}</div>
          <input aria-label={t('skills.f_name')} value={draft().name} onInput={e => upd('name', e.target.value)} style={box} />
          <input aria-label={t('skills.f_desc')} value={draft().description} onInput={e => upd('description', e.target.value)} style={box} />
          <textarea aria-label={t('skills.f_body')} rows={12} value={draft().body} onInput={e => upd('body', e.target.value)}
                    style={box + ';resize:vertical;font-family:var(--font)'} />
          <Show when={problems().length}>
            <ul role="alert" style="margin:0;padding-left:18px;font-size:var(--fs-xs);color:#f87171">
              <For each={problems()}>{p => <li>{p}</li>}</For>
            </ul>
          </Show>
          <label style="font-size:var(--fs-xs);display:flex;gap:6px;align-items:center">
            <input type="checkbox" checked={ok()} onChange={e => setOk(e.target.checked)} /> {t('skills.approve')}
          </label>
          <div style="display:flex;gap:6px">
            <button class="btn btn-ghost" style="font-size:var(--fs-sm)" onClick={check}>{t('skills.validate')}</button>
            <button class="btn btn-glass" style="font-size:var(--fs-sm)" disabled={!ok()} onClick={save}>{t('skills.save')}</button>
            <button class="btn btn-ghost" style="font-size:var(--fs-sm)" onClick={() => setDraft(null)}>{t('chat.close')}</button>
          </div>
        </div>
      </Show>
    </div>
  )
}
