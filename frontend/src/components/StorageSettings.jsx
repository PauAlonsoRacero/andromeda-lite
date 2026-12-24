import { toast } from './Toaster.jsx'
import SettingsFold from './SettingsFold.jsx'
import { ask } from '../services/dialog.js'
/**
 * StorageSettings.jsx — «Almacenamiento»: cuánto ocupa cada cosa de Andromeda, dónde vive, copias de seguridad y limpieza.
 * Datos: /api/storage/report (tamaños, nunca contenido),
 * /api/backup/* (copias). Cada borrado se limita a una categoría concreta y pide confirmar lo que no se puede deshacer.
 */
import { createSignal, For, Show, onMount, createMemo } from 'solid-js'
import { t } from '../stores/i18n.js'
import { fmtBytes } from '../services/format.js'
import BackupDialog from './BackupDialog.jsx'

const J = { 'Content-Type': 'application/json' }
const when = (ts) => { try { return new Date(ts * 1000).toLocaleString() } catch { return '' } }
const post = async (u, body = {}) => { try { const r = await fetch(u, { method: 'POST', headers: J, body: JSON.stringify(body) }); return { ok: r.ok, status: r.status, j: await r.json().catch(() => ({})) } } catch { return { ok: false, status: 0, j: {} } } }

// Orden y color de cada categoría (variables de la paleta; el último tono se reparte entre «otros»)
const CATS = [
  ['models', '#bf5af2'], ['workspace', '#5ac8fa'], ['conversations', '#ff9f0a'], ['memory', '#ff6b81'], ['versions', '#34c759'],
  ['backups', '#4a8dff'], ['traces', '#ffd60a'], ['training', '#ac8e68'], ['settings', '#9a9aa2'], ['other', '#64748b'],
]

export default function StorageSettings() {
  const [rep, setRep] = createSignal(null)
  const [failed, setFailed] = createSignal(false)
  const [note, setNote] = createSignal('')
  const [busy, setBusy] = createSignal('')
  const [showRestore, setShowRestore] = createSignal(false)
  // Borrar un modelo: pide confirmar en la propia fila; al borrar, la fila se pliega con una animación y recién entonces desaparece
  const [askModel, setAskModel] = createSignal('')
  const [removing, setRemoving] = createSignal(new Set())
  const [gone, setGone] = createSignal(new Set())
  const mark = (set, setter, name) => setter(new Set([...set(), name]))
  async function deleteModel(name) {
    setBusy('model:' + name)
    const r = await post('/api/storage/delete-model', { name, confirm: true })
    setBusy(''); setAskModel('')
    if (!r.ok) { setNote(`${t('sto.model_error')} ${name}`); return }
    mark(removing, setRemoving, name)
    setTimeout(() => { mark(gone, setGone, name); setNote(''); toast.success(`${t('sto.model_deleted')} ${name} · ${fmtBytes(r.j.bytes_freed || 0)}`); load() }, 520)
  }
  const models = createMemo(() => (rep()?.models?.models || []).filter(m => !gone().has(m.name)))

  async function load() {
    const get = async (u) => { try { const r = await fetch(u); return r.ok ? await r.json() : null } catch { return null } }
    const r = await get('/api/storage/report')
    setFailed(!r)
    if (r) setRep(r)
  }
  onMount(load)

  // Tamaño por categoría, ya fusionando lo que viene de cada fuente
  const sizes = createMemo(() => {
    const r = rep(); if (!r) return {}
    return { ...(r.data?.categories || {}), models: r.models?.bytes || 0, workspace: r.workspace?.bytes || 0 }
  })
  const total = createMemo(() => Object.values(sizes()).reduce((a, b) => a + b, 0))
  const rows = createMemo(() => CATS.map(([id, color]) => ({ id, color, bytes: sizes()[id] || 0 })).filter(c => c.bytes > 0).sort((a, b) => b.bytes - a.bytes))
  const diskPct = () => { const d = rep()?.disk; return d ? Math.min(100, Math.round(d.used / d.total * 100)) : 0 }

  const done = (msg) => { setNote(''); toast.success(msg); load() }
  // Carpeta de trabajo del agente (donde crea y lee archivos)
  const [wsRoot, setWsRoot] = createSignal('')
  const [wsDraft, setWsDraft] = createSignal('')
  const [wsErr, setWsErr] = createSignal('')
  async function loadWs() { try { const r = await fetch('/api/files/root'); const j = await r.json(); setWsRoot(j.root || ''); setWsDraft(j.root || '') } catch { /* sin servidor */ } }
  onMount(loadWs)
  async function saveWs(reset = false) {
    setWsErr('')
    try {
      const r = await fetch('/api/files/root', { method: 'PUT', headers: J, body: JSON.stringify({ path: reset ? '' : wsDraft() }) })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) { setWsErr(j.error || t('sto.error')); return }
      setWsRoot(j.root); setWsDraft(j.root); setNote(''); toast.success(t('sto.ws_saved'))
    } catch { setWsErr(t('sto.error')) }
  }
  async function pruneBackups() {
    if (!await ask(t('sto.prune'))) return
    setBusy('backups'); const r = await post('/api/storage/prune-backups', { keep: 5 })
    setBusy(''); done(r.ok ? `${t('sto.cleaned')} ${fmtBytes(r.j.bytes_freed || 0)}` : t('sto.error'))
  }
  async function backupNow(encrypted = false) {
    // CORE-09: copia cifrada opcional con contraseña (mín. 8). La contraseña no se guarda en ningún sitio.
    let password
    if (encrypted) {
      password = await ask(t('bk.password_new'), 'password') || ''
      if (!password) return
      if (password.length < 8 || password !== (await ask(t('bk.password_repeat'), 'password') || '')) { setNote(t('bk.password_mismatch')); return }
    }
    setBusy('backup'); let r = await post('/api/backup/export', password ? { password } : {})
    if (r.status === 401 && r.j.reauth) {             // SEC-08: con cuenta iniciada, exportar pide su contraseña
      const current_password = await ask(t('err.reauth_required'), 'password') || ''
      r = current_password ? await post('/api/backup/export', { ...(password ? { password } : {}), current_password }) : r
    }
    setBusy(''); done(r.ok ? (password ? t('sto.backup_done_enc') : t('sto.backup_done')) : t('sto.error'))
  }
  async function openFolder(which) {
    const r = await post('/api/storage/open-folder', { which })
    if (!r.ok || !r.j.opened) setNote(`${t('sto.open_failed')} ${r.j.path || ''}`)
  }
  const lastBackup = () => (rep()?.backups || []).find(b => b.kind === 'copia')
  const Folder = (p) => (
    <div class="sto-folder">
      <div style="flex:1;min-width:0"><b>{t(`sto.f_${p.which}`)}</b><small class="sto-path">{p.path}</small></div>
      <button class="sp-undo" onClick={() => openFolder(p.which)}>{t('sto.open')}</button>
    </div>
  )

  return (
    <div class="panel-page" style="max-width:760px">
      <h3 class="section-title">{t('sto.title')}</h3>
      <p class="section-sub">{t('sto.sub')}</p>

      <div class="sheet-card" style="margin-bottom:14px">
        <b>{t('sto.ws_title')}</b>
        <p class="section-sub" style="margin:4px 0 8px">{t('sto.ws_sub')}</p>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <input class="g-input" style="flex:1;min-width:220px;font-family:var(--mono)" value={wsDraft()} placeholder={t('sto.ws_ph')}
            onInput={(e) => setWsDraft(e.currentTarget.value)} aria-label={t('sto.ws_title')} />
          <button class="btn btn-primary" disabled={!wsDraft().trim() || wsDraft().trim() === wsRoot()} onClick={() => saveWs(false)}>{t('sto.ws_save')}</button>
          <button class="btn btn-glass" onClick={() => saveWs(true)}>{t('sto.ws_reset')}</button>
        </div>
        <Show when={wsErr()}><div class="sheet-note" role="alert">⚠ {wsErr()}</div></Show>
      </div>

      <Show when={failed()}><p role="alert">{t('sto.error')} <button class="btn btn-glass" onClick={load}>{t('state.retry')}</button></p></Show>
      <Show when={rep()} fallback={!failed() && <p class="sp-empty" style="padding:8px 0">{t('sto.loading')}</p>}>
        {/* Resumen: cuánto ocupa Andromeda y cuánto queda en el disco */}
        <div class="sheet-card sto-sum">
          <div class="sto-total"><b>{fmtBytes(total())}</b><span>{t('sto.total_andromeda')}</span></div>
          <div class="sto-stack" role="img" aria-label={t('sto.breakdown')}>
            <For each={rows()}>{(c) => <i style={{ width: `${Math.max(1, c.bytes / total() * 100)}%`, background: c.color }} title={`${t('sto.c_' + c.id)} · ${fmtBytes(c.bytes)}`} />}</For>
          </div>
          <Show when={rep().disk}>
            <div class="sheet-kv" style="margin-top:10px"><span>{t('sto.disk')}</span><b>{fmtBytes(rep().disk.free)} / {fmtBytes(rep().disk.total)}</b></div>
            <div class="sto-disk" aria-hidden="true"><i style={{ width: `${diskPct()}%` }} classList={{ low: rep().disk.free < 10 * 1024 ** 3 }} /></div>
            <Show when={rep().disk.free < 10 * 1024 ** 3}><div class="sheet-note">⚠ {t('sto.disk_low')}</div></Show>
          </Show>
          <Show when={rep().data?.truncated || rep().workspace?.truncated}><div class="sheet-note">ℹ {t('sto.truncated')}</div></Show>
        </div>

        {/* Desglose por categoría */}
        <SettingsFold title={t('sto.breakdown')} value={fmtBytes(total())}>
        <div class="sheet-card">
          <For each={rows()}>{(c) => (
            <div class="sto-cat">
              <span class="sto-dot" style={{ background: c.color }} />
              <div style="flex:1;min-width:0"><b>{t('sto.c_' + c.id)}</b><small>{t('sto.d_' + c.id)}</small></div>
              <span class="sto-size">{fmtBytes(c.bytes)}</span>
            </div>
          )}</For>
          <Show when={!rep().models?.reachable}><div class="sheet-note">ℹ {t('sto.models_unreachable')}</div></Show>
        </div>
        </SettingsFold>
        <Show when={models().length}>
          <SettingsFold title={t('sto.c_models')} value={models().length}>
          <div class="sheet-card sto-models">
            <For each={models()}>{(m) => (
              <div class="sto-model" classList={{ removing: removing().has(m.name) }}>
                <div class="sto-model-in">
                  <div class="sto-model-row">
                    <span class="sto-model-name" title={m.name}>{m.name}</span>
                    <b>{fmtBytes(m.size)}</b>
                    <Show when={askModel() !== m.name}>
                      <button class="sto-trash" aria-label={`${t('sto.model_delete')} ${m.name}`} title={t('sto.model_delete')} onClick={() => setAskModel(m.name)}>
                        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14M10 10v7M14 10v7"/></svg>
                      </button>
                    </Show>
                  </div>
                  <Show when={askModel() === m.name}>
                    <div class="sto-model-ask" role="alertdialog" aria-label={t('sto.model_delete')}>
                      <span>{t('sto.model_confirm').replace('{size}', fmtBytes(m.size))}</span>
                      <button class="btn btn-glass" onClick={() => setAskModel('')}>{t('sto.cancel')}</button>
                      <button class="btn btn-primary sto-danger" disabled={busy() === 'model:' + m.name} onClick={() => deleteModel(m.name)}>{t('sto.model_delete')}</button>
                    </div>
                  </Show>
                </div>
              </div>
            )}</For>
            <div class="sheet-note">{t('sto.models_note')}</div>
          </div>
        </SettingsFold>
        </Show>

        {/* Dónde vive todo */}
        <SettingsFold title={t('sto.where')} value={[rep().data_dir, rep().workspace_dir, rep().backups_dir].filter(Boolean).length}>
        <div class="sheet-card">
          <Folder which="data" path={rep().data_dir} />
          <Folder which="workspace" path={rep().workspace_dir} />
          <Folder which="backups" path={rep().backups_dir} />
        </div>
        </SettingsFold>
        {/* Copias de seguridad */}
        <SettingsFold title={t('sto.backups')} value={(rep().backups || []).length}>
        <div class="sheet-card">
          <div class="sheet-kv"><span>{t('sto.last_backup')}</span><b>{lastBackup() ? when(lastBackup().modified) : t('sto.none')}</b></div>
          <For each={(rep().backups || []).slice(0, 6)}>{(b) => <div class="sheet-kv"><span>{b.name}</span><b>{fmtBytes(b.size)}</b></div>}</For>
          <Show when={(rep().backups || []).length > 6}><div class="sheet-note">+{rep().backups.length - 6}</div></Show>
          <div class="sheet-actions">
            <button class="btn btn-primary" disabled={busy() === 'backup'} onClick={() => backupNow(false)}>{t('sto.backup_now')}</button>
            <button class="btn btn-glass" disabled={busy() === 'backup'} onClick={() => backupNow(true)}>🔒 {t('sto.backup_now_enc')}</button>
            <button class="btn btn-glass" onClick={() => openFolder('backups')}>{t('sto.open')} · {t('sto.f_backups')}</button>
            <button class="btn btn-glass" onClick={() => setShowRestore(true)}>{t('sto.restore')}</button>
            <button class="btn btn-glass" disabled={busy() === 'backups' || (rep().backups || []).length <= 5} onClick={pruneBackups}>{t('sto.prune')}</button>
          </div>
          <div class="sheet-note">{t('sto.backup_note')}</div>
        </div>
        </SettingsFold>
        </Show>

      <Show when={note()}><p class="sp-note" role="status">{note()}</p></Show>
      <Show when={showRestore()}><BackupDialog onClose={() => { setShowRestore(false); load() }} /></Show>
    </div>
  )
}
