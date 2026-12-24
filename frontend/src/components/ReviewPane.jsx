/**
 * ReviewPane.jsx — «Revisión» de UNA conversación de Andromeda Code: la principal o un hilo. Hallazgos del revisor, comprobaciones que se
 * ejecutaron y, por turno, los archivos que cambió con su diff para aceptar, rechazar, comentar o deshacer. `data` lo carga quien lo pinta.
 */
import { For, Show, createSignal, createEffect, on } from 'solid-js'
import axios from 'axios'
import Icon from './Icon.jsx'
import { Fold } from './ActivityCard.jsx'
import { toast } from './Toaster.jsx'
import { diffLines, diffStat } from '../widgets/codeMode.js'
import { t, lang } from '../stores/i18n.js'
import { tp } from '../services/pmnText.js'
import { errorMessage } from '../services/errors.js'
import { fileState, reviewBody, nextAction, summaryParts, hasHunks, hunkBody, hunkOutcome, hunkDoneKey, hunkActions, hunkKeyAction, nextHunkIndex,
  sortFindings, turnTitle } from '../services/review.js'
import { commentKey, commentsMessage } from '../services/codeLayout.js'

const CHECK_ICON = { passed: 'check', failed: 'close', unknown: 'warning' }

export default function ReviewPane(props) {
  const [msg, setMsg] = createSignal('')
  const [sel, setSel] = createSignal(null)
  const [files, setFiles] = createSignal([])
  const [summary, setSummary] = createSignal(null)
  const [conflict, setConflict] = createSignal(null)       // {path} esperando confirmar «rechazar de todos modos»
  const [openCheck, setOpenCheck] = createSignal(null)
  const turns = () => props.data?.turns || []
  const findings = () => sortFindings(props.data?.findings)
  const clock = (ts) => new Date(ts * 1000).toLocaleTimeString(lang(), { hour: '2-digit', minute: '2-digit' })
  // Al abrirla, o si llega un turno nuevo, se ve el último
  createEffect(on(() => [props.folderId, props.conv, turns()[0]?.cp], ([, , cp]) => { if (cp != null) show(cp); else { setSel(null); setFiles([]); setSummary(null) } }))
  async function setFinding(f, state) {
    try { await axios.post(`/api/code/folders/${props.folderId}/review/findings/${f.id}`, { conv: props.conv, state }); props.onReload?.() } catch (e) { setMsg(errorMessage(e)) }
  }
  // UX-001 (5): comentarios por línea en el diff → un mensaje para el agente
  const [comments, setComments] = createSignal([])
  const [editing, setEditing] = createSignal(null)          // {path, hunk, line, kind, code, text}
  const commentOf = (path, hunk, line) => comments().find(c => commentKey(c.path, c.hunk, c.line) === commentKey(path, hunk, line))
  function startComment(path, hunk, line, l) {
    const prev = commentOf(path, hunk, line)
    setEditing({ path, hunk, line, kind: l.kind, code: l.text || '', text: prev?.text || '' })
  }
  function saveComment() {
    const e = editing()
    if (!e) return
    const rest = comments().filter(c => commentKey(c.path, c.hunk, c.line) !== commentKey(e.path, e.hunk, e.line))
    setComments(e.text.trim() ? [...rest, { ...e }] : rest)
    setEditing(null)
  }
  function sendComments() {
    const m = commentsMessage(comments(), t('ux.code.comments_intro'))
    if (!m) return
    props.onSend(m); setComments([]); setEditing(null)
  }
  createEffect(on(() => [props.folderId, props.conv], () => { setComments([]); setEditing(null) }, { defer: true }))
  async function show(cp, keep = false) {
    setSel(cp)
    if (!keep) setMsg('')
    setConflict(null)
    const at = props.folderId
    try { const d = (await axios.get(`/api/code/folders/${props.folderId}/changes/${cp}`)).data; if (sel() !== cp || at !== props.folderId) return; setFiles(d.files || []); setSummary(d.summary || null) } catch (e) { setFiles([]); setSummary(null); setMsg(errorMessage(e)) }
  }
  async function review(path, action, force = false) {
    setMsg('')
    const r = await axios.post(`/api/code/folders/${props.folderId}/changes/${sel()}/review`, reviewBody(path, action, force), { validateStatus: () => true })
    const next = nextAction({ status: r.status, data: r.data })
    if (next === 'confirm_force') { setConflict({ path }); return }
    if (next === 'error') { setMsg(r.data?.detail || r.data?.error || `HTTP ${r.status}`); return }
    setConflict(null)
    if (action === 'reject') toast.success(t('code.rejected_file'))
    await show(sel())
  }
  // CODE-06: revisión por bloque. El servidor solo actúa si el archivo es exactamente lo esperado; si no, 409 y no toca nada.
  const hunkEl = (path, index) => [...document.querySelectorAll('[data-testid="review-hunk"]')].find(el => el.dataset.path === path && el.dataset.index === String(index))
  const focusHunk = (path, index) => queueMicrotask(() => setTimeout(() => hunkEl(path, index)?.focus(), 0))
  async function reviewHunk(f, h, action) {
    if (!hunkActions(h.state).includes(action)) return
    const r = await axios.post(`/api/code/folders/${props.folderId}/changes/${sel()}/review`, hunkBody(f.path, h.id, action), { validateStatus: () => true })
    const out = hunkOutcome({ status: r.status, data: r.data })
    if (out === 'done') {
      toast.success(t('code.hunk_' + hunkDoneKey(h.state, action) + '_ok'))
      await show(sel(), true)
      focusHunk(f.path, nextHunkIndex(h.index, f.hunks.length, 'next'))
      return
    }
    setMsg(out === 'conflict' ? t('code.hunk_conflict') : out === 'stale' ? t('code.hunk_stale') : out === 'unsupported' ? t('err.code_hunk_unsupported') : (r.data?.detail || r.data?.error || `HTTP ${r.status}`))
    if (out !== 'error') await show(sel(), true)
  }
  function onHunkKey(e, f, h) {
    const a = hunkKeyAction(e)
    if (!a) return
    e.preventDefault()
    if (a === 'next' || a === 'prev') { focusHunk(f.path, nextHunkIndex(h.index, f.hunks.length, a)); return }
    reviewHunk(f, h, a)
  }
  async function undo(cp) {
    try {
      await axios.post(`/api/code/folders/${props.folderId}/checkpoints/${cp}/restore`, {})
      toast.success(t('code.undone')); setFiles([]); setSel(null); props.onReload?.()
    } catch (e) { setMsg(errorMessage(e)) }
  }
  const LineComment = (lp) => {
    // Gutter de comentario + editor/comentario guardado bajo la línea (UX-001 punto 5)
    const c = () => commentOf(lp.path, lp.hunk, lp.i)
    const ed = () => { const e = editing(); return e && commentKey(e.path, e.hunk, e.line) === commentKey(lp.path, lp.hunk, lp.i) }
    return (
      <>
        <div class={`d-${lp.l.kind} code-line`} classList={{ 'has-c': !!c() }}>
          <button class="code-line-c" data-testid="line-comment" aria-label={t('ux.code.comment_line').replace('{n}', lp.i + 1)}
            onClick={() => startComment(lp.path, lp.hunk, lp.i, lp.l)}>+</button>{lp.prefix + (lp.l.text || ' ')}
        </div>
        <Show when={ed()}>
          <div class="code-lc-edit" role="group" aria-label={t('ux.code.comment_line').replace('{n}', lp.i + 1)}>
            <textarea rows="2" value={editing().text} aria-label={t('ux.code.comment_ph')} placeholder={t('ux.code.comment_ph')}
              ref={(el) => queueMicrotask(() => el?.focus())}
              onInput={(e) => setEditing({ ...editing(), text: e.currentTarget.value })}
              onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); saveComment() } if (e.key === 'Escape') { e.preventDefault(); setEditing(null) } e.stopPropagation() }} />
            <div class="code-rev-actions">
              <button class="code-undo" data-testid="line-comment-save" onClick={saveComment}>{t('ux.code.comment_save')}</button>
              <button class="code-undo" onClick={() => setEditing(null)}>{t('common.cancel')}</button>
            </div>
          </div>
        </Show>
        <Show when={c() && !ed()}><div class="code-lc" data-testid="line-comment-text">{c().text}</div></Show>
      </>
    )
  }
  return (
    <div class="code-changes" data-testid="review-pane">
      <Show when={findings().length}>
        <ul class="rev-findings" aria-label={tp('pmn.rev_findings')}>
          <For each={findings()}>{(f) => (
            <li data-testid="review-finding" data-severity={f.severity} data-state={f.state}>
              <span class="rev-sev" role="img" aria-label={tp(`pmn.rev_sev_${f.severity}`)} />
              <div>
                <b>{f.title}</b><Show when={f.file}><code>{f.file}{f.line ? `:${f.line}` : ''}</code></Show>
                <Show when={f.detail && f.state === 'open'}><p>{f.detail}</p></Show>
              </div>
              <Show when={f.state === 'open'} fallback={<button class="code-undo" onClick={() => setFinding(f, 'open')}>{tp('pmn.rev_reopen')}</button>}>
                <button class="code-undo" data-testid="finding-done" onClick={() => setFinding(f, 'fixed')}>{tp('pmn.rev_done')}</button>
              </Show>
            </li>
          )}</For>
        </ul>
      </Show>
      <Show when={props.data?.checks?.length}>
        <ul class="rev-checks" aria-label={tp('pmn.rev_checks')}>
          <For each={props.data.checks.slice(0, 6)}>{(c) => (
            <li data-testid="review-check" data-state={c.state}>
              <button type="button" aria-expanded={openCheck() === c.id} disabled={!c.detail} onClick={() => setOpenCheck(v => (v === c.id ? null : c.id))}>
                <Icon name={CHECK_ICON[c.state]} size={12} /><span>{['revisor', 'verify', 'browser', 'bugbot'].includes(c.name) ? tp(`pmn.rev_check_${c.name}`) : c.name}<Show when={c.target}><small>{c.target}</small></Show></span><time>{clock(c.ts)}</time>
              </button>
              <Fold open={openCheck() === c.id}><pre class="code-diff">{c.detail}</pre>
                <Show when={openCheck() === c.id && c.shots?.desktop}><div class="rev-shots">
                  <For each={['desktop', 'mobile']}>{(v) => <img src={`/api/code/page-shots/${c.shots[v]}`} data-view={v} alt={`${c.target} · ${tp(`pmn.shot_${v}`)}`} loading="lazy" />}</For>
                </div></Show></Fold>
            </li>
          )}</For>
        </ul>
      </Show>
      <Show when={turns().length} fallback={<div class="code-none">{t('code.none')}</div>}>
        <div class="code-group">
          <For each={turns().slice(0, 12)}>{(c) => (
            <button class={`code-cp${sel() === c.cp ? ' on' : ''}`} aria-pressed={sel() === c.cp} onClick={() => show(c.cp)}>
              <span class="code-cp-t" title={c.files.join('\n')}>{turnTitle(c.files)}</span>
              <Show when={c.irreversible}><i class="code-badge" data-testid="cp-irreversible" title={tp('pmn.rw_irr_badge')}>{'\u26A0 '}{c.irreversible}</i></Show>
              <time class="code-cp-id">{clock(c.created)}</time>
            </button>
          )}</For>
        </div>
              <Show when={sel() !== null}>
                <Show when={summary()}><div class="code-rev-sum" role="status" data-testid="review-summary">{t('code.rev_summary').replace('{done}', summaryParts(summary()).reviewed).replace('{total}', summaryParts(summary()).total)}</div></Show>
                <For each={files()}>{(f) => (
                  <details open class="code-file" data-testid="review-file" data-state={fileState(f)}>
                    <summary><span class="code-file-n">{f.path}</span><span class="code-stat"><b class="add">+{diffStat(f.diff).add}</b> <b class="del">−{diffStat(f.diff).del}</b></span>
                      <span class="code-rev-state" data-testid="review-state">{t('code.rev_' + fileState(f))}</span></summary><div class="disclosure-grid"><div>
                    <Show when={hasHunks(f)} fallback={<>
                      <pre class="code-diff"><For each={diffLines(f.diff)}>{(l, i) => <LineComment path={f.path} hunk={null} i={i()} l={l} prefix="" />}</For></pre>
                      <Show when={f.hunks_reason}><p class="code-rev-note" data-testid="review-only-file">{t('code.hunk_only_file')}</p></Show>
                    </>}>
                      <p class="code-rev-note">{t('code.hunk_keys')}</p>
                      <Show when={f.conflict && f.review !== 'rejected'}><p class="code-rev-note" data-testid="review-hunk-conflict">{t('code.hunk_conflict')}</p></Show>
                      <div class="code-hunks" role="list" aria-label={f.path}>
                        <For each={f.hunks}>{(h) => {
                          const title = () => t('code.hunk_title').replace('{n}', h.index + 1).replace('{total}', f.hunks.length)
                          return (
                            <section class="code-hunk" role="listitem" tabindex="0" data-testid="review-hunk" data-path={f.path} data-index={h.index} data-state={h.state}
                              aria-label={`${title()}: ${t('code.hunk_' + h.state)}`} aria-keyshortcuts="A R ArrowUp ArrowDown" onKeyDown={(e) => onHunkKey(e, f, h)}>
                              <div class="code-hunk-head"><code class="code-hunk-h">{h.header}</code><span class="code-stat"><b class="add">+{h.added}</b> <b class="del">−{h.removed}</b></span>
                                <span class="code-hunk-state" data-testid="hunk-state">{t('code.hunk_' + h.state)}</span></div>
                              <pre class="code-diff"><For each={h.lines}>{(l, i) => <LineComment path={f.path} hunk={h.index} i={i()} l={l} prefix={l.kind === 'add' ? '+' : l.kind === 'del' ? '−' : ' '} />}</For></pre>
                              <Show when={h.truncated}><p class="code-rev-note">{t('code.hunk_truncated')}</p></Show>
                              <Show when={h.no_newline_at_eof}><p class="code-rev-note">{t('code.hunk_no_eol')}</p></Show>
                              <Show when={!f.conflict}>
                                <div class="code-rev-actions">
                                  <For each={hunkActions(h.state)}>{(a) => (
                                    <button class="code-undo" data-testid={`hunk-${a}`} aria-label={`${a === 'accept' && h.state === 'rejected' ? t('code.hunk_reapply') : t('code.hunk_' + a)} — ${title()}`}
                                      onClick={() => reviewHunk(f, h, a)}>{a === 'accept' && h.state === 'rejected' ? t('code.hunk_reapply') : t('code.hunk_' + a)}</button>
                                  )}</For>
                                </div>
                              </Show>
                            </section>
                          )
                        }}</For>
                      </div>
                    </Show>
                    <Show when={f.truncated && !hasHunks(f)}><p class="code-rev-note">{t('code.rev_truncated')}</p></Show>
                    <Show when={fileState(f) === 'pending' || fileState(f) === 'conflict' || fileState(f) === 'partial'}>
                      <div class="code-rev-actions">
                        <button class="code-undo" data-testid="review-accept" onClick={() => review(f.path, 'accept')}>{fileState(f) === 'partial' ? t('code.rev_accept_rest') : t('code.rev_accept')}</button>
                        <button class="code-undo" data-testid="review-reject" onClick={() => review(f.path, 'reject')}>{t('code.rev_reject')}</button>
                      </div>
                    </Show>
                    <Show when={conflict()?.path === f.path}>
                      <div class="code-rev-conflict" role="alertdialog" aria-label={t('code.rev_conflict_t')} data-testid="review-conflict">
                        <p>{t('code.rev_conflict')}</p>
                        <button class="code-undo" data-testid="review-force" onClick={() => review(f.path, 'reject', true)}>{t('code.rev_force')}</button>
                        <button class="code-undo" onClick={() => setConflict(null)}>{t('code.rev_keep')}</button>
                      </div>
                    </Show>
                  </div></div></details>
                )}</For>
                <Show when={comments().length}>
                  <div class="code-lc-send" role="status">
                    <span>{t('ux.code.comments_n').replace('{n}', comments().length)}</span>
                    <button class="code-undo" data-testid="line-comments-send" onClick={sendComments}>{t('ux.code.comments_send')}</button>
                  </div>
                </Show>
                <button class="code-undo" onClick={() => undo(sel())}>{t('code.undo')}</button>
                <button class="code-undo" data-testid="rewind-open" onClick={() => props.onRewind(sel())}>{t('code.rw_open')}</button>
              </Show>
      </Show>
      <Show when={msg()}><div class="code-note" role="status">{msg()}</div></Show>
    </div>
  )
}
