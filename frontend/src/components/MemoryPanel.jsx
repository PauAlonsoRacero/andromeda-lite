import { toast } from './Toaster.jsx'
import { ask } from '../services/dialog.js'
/**
 * MemoryPanel.jsx — Memoria estilo Claude: UN solo bloque de texto cohesivo
 * con lo que Andromeda sabe del usuario (nombre, idioma, stack, preferencias),
 * no una lista de declaraciones sueltas.
 *
 * - Se genera sola al chatear (si el toggle "Generar memoria" está activo).
 * - Los hechos del mismo tipo se REEMPLAZAN (catalán sustituye a alemán).
 * - El usuario puede editar el bloque entero a mano; su texto manda.
 */
import { createSignal, onMount, onCleanup, Show } from 'solid-js'
import axios from 'axios'
import MemoryFiles from './MemoryFiles.jsx'
import { t } from '../stores/i18n.js'
import InfoButton from './InfoButton.jsx'

export default function MemoryPanel() {
  const [profile, setProfile] = createSignal(null)   // {text, facts, manual, updated_at, is_empty}
  const [loading, setLoading] = createSignal(true)
  const [editing, setEditing] = createSignal(false)
  const [draft, setDraft]     = createSignal('')
  const [saving, setSaving]   = createSignal(false)

  function flash(type, text) {
    toast[type === 'error' ? 'error' : 'success'](text)
  }

  onMount(load)

  // Memoria por significado: se activa sola al arrancar si el modelo de embeddings ya está instalado. SEC-11: si
  // falta, NO se descarga sin permiso: se muestra el botón «Descargar» (o el ajuste de Capacidades).
  const [sem, setSem] = createSignal(null)
  let semTimer
  const cargarSem = async () => {
    try {
      const d = (await axios.get('/api/memory/semantic')).data
      setSem(d)
      if (!['downloading', 'pending', 'waiting_ollama', 'queued'].includes(d.status)) clearInterval(semTimer)
    } catch { clearInterval(semTimer) }
  }
  onMount(() => { cargarSem(); semTimer = setInterval(() => { if (!document.hidden) cargarSem() }, 2000) })
  async function descargarSem() {
    try {
      await axios.post('/api/memory/semantic/download', { confirm: true })
      clearInterval(semTimer); semTimer = setInterval(cargarSem, 2000); cargarSem()
    } catch (e) { setSem({ ...(sem() || {}), status: e?.response?.status === 409 ? 'offline' : 'error' }) }
  }
  onCleanup(() => clearInterval(semTimer))
  async function load() {
    setLoading(true)
    try {
      const r = await axios.get('/api/memory/profile')
      setProfile(r.data)
    } catch { setProfile({ text: '', is_empty: true }) }
    setLoading(false)
  }

  function startEdit() {
    setDraft(profile()?.text || '')
    setEditing(true)
  }

  async function save() {
    setSaving(true)
    try {
      const r = await axios.put('/api/memory/profile', { text: draft() })
      setProfile(r.data)
      setEditing(false)
      flash('ok', t('mem.saved'))
    } catch {
      flash('err', t('mem.save_err'))
    }
    setSaving(false)
  }

  async function clearAll() {
    if (!await ask(t('mem.clear_confirm'))) return
    try {
      await axios.delete('/api/memory/profile')
      await load()
      flash('ok', t('mem.cleared'))
    } catch { flash('err', t('mem.save_err')) }
  }

  const updatedLabel = () => {
    const u = profile()?.updated_at
    if (!u) return ''
    try { return new Date(u).toLocaleString() } catch { return '' }
  }

  return (
    <div class="panel-page" style="max-width:760px">
      <Show when={sem()}>
        <div class={`sem-status sem-${sem().status}`} role="status">
          <span class="sem-dot" aria-hidden="true" />
          <span>
            {t('mem.semantic_' + sem().status)}
            <Show when={sem().status === 'downloading'}> · {sem().progress}%</Show>
            <Show when={sem().status === 'ready' && sem().backfilled}> · {sem().backfilled} {t('mem.semantic_backfilled')}</Show>
          </span>
          <Show when={sem().status === 'needs_consent'}>
            <button class="btn btn-glass" style="font-size:var(--fs-xs);padding:4px 10px;margin-left:auto"
                    onClick={descargarSem}>{t('mem.semantic_download')}</button>
          </Show>
        </div>
      </Show>
      {/* Ajustes y memoria organizada, como en Claude */}
      <MemoryFiles />
      <div class="panel-page-header" style="margin-top:22px">
        <div>
          <div style="display:flex;align-items:center;gap:9px"><div class="panel-page-title">{t('mem.title')}</div><InfoButton title={t('mem.title')} intro={t('info.mem.intro')} tip={t('info.mem.tip')} items={[
            { h: t('info.mem.1h'), d: t('info.mem.1d') },
            { h: t('info.mem.2h'), d: t('info.mem.2d') },
            { h: t('info.mem.3h'), d: t('info.mem.3d') },
            { h: t('info.mem.4h'), d: t('info.mem.4d') },
          ]} /></div>
          <div class="panel-page-sub">{t('mem.subtitle')}</div>
        </div>
        <button class="btn btn-ghost" onClick={load} title={t('mem.refresh')} aria-label={t('mem.refresh')}>↺</button>
      </div>

      <Show when={!loading()} fallback={
        <div class="card" style="text-align:center;padding:40px"><div class="spin" style="width:20px;height:20px;margin:0 auto" /></div>
      }>
        <div class="card">
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px">
            <div style="font-size:var(--fs-base);font-weight:700;color:var(--text-1)">{t('mem.block_title')}</div>
            <Show when={!editing()}>
              <button class="btn btn-ghost btn-sm" onClick={startEdit}>{t('mem.edit')}</button>
            </Show>
          </div>

          {/* Modo lectura: bloque de texto cohesivo (estilo Claude) */}
          <Show when={!editing()}>
            <Show when={!profile()?.is_empty} fallback={
              <div style="padding:24px 4px;color:var(--text-3);font-size:var(--fs-base);line-height:1.6">
                {t('mem.empty_block')}
              </div>
            }>
              <div style="font-size:var(--fs-base);line-height:1.7;color:var(--text-1);white-space:pre-wrap">
                {profile()?.text}
              </div>
              <Show when={updatedLabel()}>
                <div style="margin-top:14px;font-size:var(--fs-xs);color:var(--text-3)">
                  {t('mem.updated')} · {updatedLabel()}
                </div>
              </Show>
            </Show>
          </Show>

          {/* Modo edición: textarea con todo el bloque */}
          <Show when={editing()}>
            <textarea
              class="g-input"
              value={draft()}
              onInput={e => setDraft(e.target.value)}
              placeholder={t('mem.edit_ph')}
              rows={8}
              style="width:100%;resize:vertical;font-size:var(--fs-base);line-height:1.7"
            />
            <div style="display:flex;gap:8px;margin-top:12px">
              <button class="btn btn-primary" onClick={save} disabled={saving()}>
                {saving() ? '…' : t('mem.save')}
              </button>
              <button class="btn btn-ghost" onClick={() => setEditing(false)} disabled={saving()}>
                {t('mem.cancel')}
              </button>
            </div>
          </Show>

          
        </div>

        {/* Acciones de gestión */}
        <Show when={!profile()?.is_empty && !editing()}>
          <div style="display:flex;justify-content:flex-end;margin-top:12px">
            <button class="btn btn-danger btn-sm" onClick={clearAll}>{t('mem.clear')}</button>
          </div>
        </Show>
      </Show>
    </div>
  )
}
