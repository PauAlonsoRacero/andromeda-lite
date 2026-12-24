/**
 * MemorySettings.jsx — Ajustes → Memoria, como en Claude:
 *   · Instrucciones: texto libre que se añade a TODAS las conversaciones.
 *   · Memoria: interruptores (buscar en chats, generar memoria, temas sensibles), «Tu memoria → Gestionar» e importar.
 *   · «Gestionar» abre una página «Tu Andromeda / Memoria» con lo que se recuerda: por temas, por proyectos y recuerdos sueltos
 *     (de los chats o añadidos a mano), con borrado y una caja para añadir uno nuevo.
 */
import { createSignal, createResource, For, Show, onCleanup, lazy, Suspense } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { customInstructions, setCustomInstructions } from '../stores/settings.js'
import MemoryFiles from './MemoryFiles.jsx'
import { SettingRow } from './SettingControls.jsx'
import MemoryPanel from './MemoryPanel.jsx'
import ContextPanel from './ContextPanel.jsx'
const MemoryExtras = lazy(() => import('./MemoryExtras.jsx'))   // lote P5a: revisión, siembra, wiki, MCP, perfiles, convenciones

const projectsList = () => { try { return JSON.parse(localStorage.getItem('andromeda_projects') || '[]') } catch { return [] } }

import { memoryTarget, setMemoryTarget } from '../stores/usedTarget.js'
export default function MemorySettings() {
  const target = memoryTarget()
  setMemoryTarget(null)
  const [page, setPage] = createSignal(target ? 'manage' : 'main')          // main | manage
  const [extras, setExtras] = createSignal(false)        // P5a: el panel ampliado solo se carga al abrirlo
  const [draft, setDraft] = createSignal(customInstructions())
  const [saved, setSaved] = createSignal(false)
  let tm
  const save = () => { setCustomInstructions(draft()); setSaved(true); clearTimeout(tm); tm = setTimeout(() => setSaved(false), 1600) }
  onCleanup(() => clearTimeout(tm))

  // ── Gestionar ──────────────────────────────────────────────────────────
  const [mems, { refetch }] = createResource(async () => { try { return (await axios.get('/api/memory/list')).data.memories || [] } catch { return [] } })
  const [pmem, setPmem] = createSignal({})              // memoria de cada proyecto, cargada al abrirlo
  const [openP, setOpenP] = createSignal(null)
  const [note, setNote] = createSignal('')
  async function togglePrj(p) {
    if (openP() === p.id) { setOpenP(null); return }
    setOpenP(p.id)
    if (pmem()[p.id] === undefined) { try { setPmem({ ...pmem(), [p.id]: (await axios.get(`/api/projects/${p.id}/memory`)).data.memory || '' }) } catch { setPmem({ ...pmem(), [p.id]: p.memory || '' }) } }
  }
  async function savePrj(p, v) { setPmem({ ...pmem(), [p.id]: v }); try { await axios.put(`/api/projects/${p.id}/memory`, { memory: v }) } catch { /* se reintenta al volver a editar */ } }
  async function addNote() {
    const c = note().trim(); if (!c) return
    try { await axios.post('/api/memory', { content: c, source: 'manual' }); setNote(''); refetch() } catch { /* sin servidor */ }
  }
  async function delMem(id) { try { await axios.delete(`/api/memory/${encodeURIComponent(id)}`); refetch() } catch { /* sin servidor */ } }
  const label = (m) => (m.source === 'manual' ? t('mem2.src_manual') : m.source ? t('mem2.src_chat') : t('mem2.src_other'))

  return (
    <div class="panel-page mem2">
      <Show when={page() === 'main'}>
        <div class="mem2-pg" data-pg="main">
          <h2 class="mem2-h">{t('mem2.instructions')}</h2>
          <p class="mem2-p">{t('mem2.instructions_desc')}</p>
          <textarea class="g-input mem2-ta" value={draft()} onInput={(e) => setDraft(e.currentTarget.value)} onBlur={save} maxLength={8000}
            placeholder={t('mem2.instructions_ph')} aria-label={t('mem2.instructions')} />
          <div class="mem2-state" classList={{ on: saved() }} role="status">{saved() ? t('mem2.saved') : ''}</div>

          <h2 class="mem2-h mem2-h-gap">{t('mem2.memory')}</h2>
          <MemoryFiles part="settings" />
          <SettingRow title={t('mem2.your_memory')} desc={t('mem2.your_memory_desc')}>
            <button class="btn btn-glass memf-btn" onClick={() => setPage('manage')}>{t('mem2.manage')}</button>
          </SettingRow>

          <details class="mem2-adv"><summary>{t('mem2.profile_adv')}</summary><div class="disclosure-grid"><div><MemoryPanel /></div></div></details>
          <details class="mem2-adv"><summary>{t('mem2.docs_adv')}</summary><div class="disclosure-grid"><div><ContextPanel /></div></div></details>
          <details class="mem2-adv" onToggle={(e) => setExtras(e.currentTarget.open)}><summary>{t('p5.title')}</summary><div class="disclosure-grid"><div>
            <Show when={extras()}><Suspense><MemoryExtras /></Suspense></Show></div></div></details>
        </div>
      </Show>

      <Show when={page() === 'manage'}>
        <div class="mem2-pg" data-pg="manage">
          <div class="mem2-crumb">
            <button class="mac-btn back" onClick={() => setPage('main')}>
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 3.5 5.5 8 10 12.5"/></svg>{t('mem2.your_andromeda')}
            </button>
            <span class="mem2-sl">/</span><span class="mem2-cur">{t('mem2.memory')}</span>
          </div>

          <Show when={target}>
            <section class="memory-log19" aria-live="polite">
              <strong>{target?.title || t('side.memory')}</strong>
              <Show when={target?.history?.length}>
                <span> · {target.history.length} / {target.total}</span>
                <ol>
                  <For each={target.history}>{item => (
                    <li><span>#{item.seq}</span> {t('desk19.mem_'+item.action)}</li>
                  )}</For>
                </ol>
              </Show>
            </section>
          </Show>
          <MemoryFiles part="manage" />

          <div class="memf-section">
            <div class="memf-section-title">{t('mem2.projects')}</div>
            <div class="memf-list">
              <Show when={projectsList().length} fallback={<div class="memf-empty">{t('mem2.no_projects')}</div>}>
                <For each={projectsList()}>{(p) => (
                  <div class={`mem2-prj${openP() === p.id ? ' open' : ''}`}>
                    <button class="mem2-prj-h" aria-expanded={openP() === p.id} onClick={() => togglePrj(p)}>
                      <svg class="mem2-tri" width="9" height="9" viewBox="0 0 10 10" fill="currentColor" aria-hidden="true"><path d="M2 1l6 4-6 4z"/></svg>{p.name}
                    </button>
                    <div class="mem2-fold"><div class="mem2-fold-in">
                      <textarea class="g-input" rows="5" value={pmem()[p.id] ?? ''} placeholder={t('mem2.prj_empty')} onChange={(e) => savePrj(p, e.currentTarget.value)} />
                    </div></div>
                  </div>
                )}</For>
              </Show>
            </div>
          </div>

          <div class="memf-section">
            <div class="memf-section-title">{t('mem2.saved_mems')}</div>
            <div class="memf-list">
              <Show when={(mems() || []).length} fallback={<div class="memf-empty">{t('mem2.no_mems')}</div>}>
                <For each={target ? [...mems()].sort((a,b) => Number(b.id === target.key) - Number(a.id === target.key)) : mems()}>{(m) => (
                  <div class="memf-item mem2-item">
                    <span class="memf-item-name mem2-c" classList={{ "mem-target": !!target && m.id === target.key }}>{m.content}</span>
                    <span class="memf-item-date">{label(m)}</span>
                    <button class="memf-icon" aria-label={t('art.delete')} title={t('art.delete')} onClick={() => delMem(m.id)}>
                      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6"/></svg>
                    </button>
                  </div>
                )}</For>
              </Show>
            </div>
          </div>

          <div class="mem2-add">
            <input value={note()} onInput={(e) => setNote(e.currentTarget.value)} onKeyDown={(e) => { if (e.key === 'Enter') addNote() }} placeholder={t('mem2.add_ph')} aria-label={t('mem2.add_ph')} />
            <button class="mem2-add-b" disabled={!note().trim()} onClick={addNote} aria-label={t('mem2.add')} title={t('mem2.add')}>
              <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5"/></svg>
            </button>
          </div>
        </div>
      </Show>
    </div>
  )
}
