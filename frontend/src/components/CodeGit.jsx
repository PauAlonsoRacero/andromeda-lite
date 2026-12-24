import { toast } from './Toaster.jsx'
/** CodeGit.jsx — Estado de git de la carpeta y worktrees (crear, usar como carpeta de trabajo, quitar). */
import { For, Show, createSignal, createEffect } from 'solid-js'
import axios from 'axios'
import { codeCfg, setCodeCfg } from '../stores/agent.js'
import { diffLines, diffStat, validWorktreeName } from '../widgets/codeMode.js'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'

export default function CodeGit(props) {
  const [st, setSt] = createSignal(null)
  const [wts, setWts] = createSignal([])
  const [name, setName] = createSignal('')
  const [msg, setMsg] = createSignal('')
  const [arm, setArm] = createSignal(false)
  const [ac, setAc] = createSignal(null)          // NEW-46: commits automáticos (opt-in, rama propia, sin push)
  const fid = () => codeCfg().folderId
  async function load() {
    setMsg('')
    if (!fid()) { setSt(null); setWts([]); return }
    try { setSt((await axios.get(`/api/code/folders/${fid()}/git`)).data) } catch (e) { setSt(null); setMsg(errorMessage(e)); return }
    try { setWts((await axios.get(`/api/code/folders/${fid()}/worktrees`)).data.worktrees || []) } catch { setWts([]) }
    try { setAc((await axios.get(`/api/code/folders/${fid()}/autocommit`)).data) } catch { setAc(null) }
  }
  async function toggleAc(on) {
    try { setAc((await axios.put(`/api/code/folders/${fid()}/autocommit`, { enabled: on })).data) } catch (e) { setMsg(errorMessage(e)) }
  }
  createEffect(() => { fid(); load() })
  async function create() {
    try {
      const f = (await axios.post(`/api/code/folders/${fid()}/worktrees`, { name: name().trim() })).data
      setName(''); await props.onFolders?.(); setCodeCfg({ folderId: f.id }); setMsg(''); toast.success(t('code.wt_created'))
    } catch (e) { setMsg(errorMessage(e)) }
  }
  async function remove(force = false) {
    try {
      await axios.request({ method: 'DELETE', url: `/api/code/folders/${fid()}/worktree`, data: { force } })
      setCodeCfg({ folderId: '' }); await props.onFolders?.(); setMsg(''); toast.success(t('code.wt_removed'))
    } catch (e) { setMsg(errorMessage(e)) }
  }
  const isWt = () => !!props.folders().find(f => f.id === fid())?.parent
  return (
    <div class="code-tab">
      <Show when={st()} fallback={<div class="sheet-note">{fid() ? (msg() || t('code.no_git')) : t('code.no_folder')}</div>}>
        <Show when={st().repo} fallback={<div class="sheet-note">{t('code.no_repo')}</div>}>
          <div><b>{t('code.branch')}:</b> {st().branch || '—'} · {st().files.length} {t('code.files')}</div>
          <Show when={ac()}>
            <label class="code-gitfile"><input type="checkbox" checked={ac().enabled} onChange={(e) => toggleAc(e.currentTarget.checked)} /> {t('code.ac_label')}</label>
            <Show when={ac().enabled}><div class="sheet-note">{t('code.ac_branch')}: <code>{ac().branch}</code> · {ac().commits.length}</div></Show>
          </Show>
          <For each={st().files.slice(0, 20)}>{(f) => <div class="code-gitfile"><code>{f.status}</code> {f.path}</div>}</For>
          <Show when={st().diff}>
            <details class="code-file"><summary>{t('code.diff')} <span class="code-stat">+{diffStat(st().diff).add} −{diffStat(st().diff).del}</span></summary><div class="disclosure-grid"><div>
              <pre class="code-diff"><For each={diffLines(st().diff)}>{(l) => <div class={`d-${l.kind}`}>{l.text || ' '}</div>}</For></pre>
            </div></div></details>
          </Show>
          <b>{t('code.worktrees')}</b>
          <For each={wts()}>{(w) => <div class="code-gitfile"><code>{w.branch || w.head}</code> {w.path}</div>}</For>
          <div class="code-add">
            <input type="text" maxlength="41" placeholder={t('code.wt_ph')} value={name()} onInput={(e) => setName(e.currentTarget.value)} aria-label={t('code.wt_ph')} />
            <button class="btn btn-glass" disabled={!validWorktreeName(name())} onClick={create}>{t('code.wt_new')}</button>
          </div>
          <Show when={isWt()}>
            <div class="code-add">
              <button class="btn btn-glass" onClick={() => remove(false)}>{t('code.wt_remove')}</button>
              <button class="btn btn-glass" onClick={() => { if (arm()) { setArm(false); remove(true) } else setArm(true) }}>{arm() ? t('code.wt_force_q') : t('code.wt_force')}</button>
            </div>
          </Show>
        </Show>
      </Show>
      <Show when={msg() && st()}><div class="sheet-note" role="status">{msg()}</div></Show>
    </div>
  )
}
