/**
 * EnvProfiles.jsx — Perfiles de entorno de la carpeta de Code (dentro del panel «Entornos»), como los entornos de Claude Code pero
 * locales: dónde se ejecutan los comandos del agente (este ordenador o el contenedor Linux sin red), si tienen red, variables NO
 * secretas y un guion de preparación que lanzas tú (con confirmación en línea). Se guardan en tu equipo, nunca en el repositorio.
 * La sesión elige perfil («Usar en esta sesión»); sin elegir, vale el predeterminado de la carpeta. Los hilos heredan el de la sesión.
 */
import { For, Show, createSignal, createResource } from 'solid-js'
import axios from 'axios'
import { t as tMain } from '../stores/i18n.js'
import { tp } from '../services/pmnText.js'
import { codeCfg, setCodeCfg } from '../stores/agent.js'
import { profileForm, profileBody, envpErr } from '../services/envProfiles.js'
// Textos thr.* / envp.* en el espacio bajo demanda (i18n/pmn): el diccionario principal está en su presupuesto de tamaño
const t = (k) => (/^(thr|envp)\./.test(k) ? tp(k) : tMain(k))

export default function EnvProfiles() {
  const fid = () => codeCfg().folderId
  const [data, { refetch }] = createResource(fid, async (f) => (f ? (await axios.get('/api/code/env-profiles', { params: { folder: f } })).data : null))
  const [edit, setEdit] = createSignal(null)      // formulario {name, runtime, network, vars, setup, isNew}
  const [ask, setAsk] = createSignal('')          // nombre del perfil cuya preparación se está confirmando
  const [busy, setBusy] = createSignal('')
  const [msg, setMsg] = createSignal('')
  const [out, setOut] = createSignal(null)        // resultado de la última preparación
  const using = () => codeCfg().envProfile || data()?.default || ''

  async function guardar() {
    const f = edit()
    setBusy('save'); setMsg('')
    try {
      await axios.put(`/api/code/env-profiles/${encodeURIComponent(fid())}/${encodeURIComponent(f.name.trim())}`, profileBody(f))
      setEdit(null); await refetch()
    } catch (e) { setMsg(envpErr(e?.response?.data, t)) } finally { setBusy('') }
  }
  async function preparar(name) {
    setBusy('setup:' + name); setMsg(''); setAsk('')
    try {
      const r = await axios.post(`/api/code/env-profiles/${encodeURIComponent(fid())}/${encodeURIComponent(name)}/setup`, { confirm: true })
      setOut({ name, ...r.data.status }); await refetch()
    } catch (e) { setMsg(envpErr(e?.response?.data, t)) } finally { setBusy('') }
  }
  async function quitar(name) {
    try { await axios.delete(`/api/code/env-profiles/${encodeURIComponent(fid())}/${encodeURIComponent(name)}`) } catch { /* ya no estaba */ }
    if (codeCfg().envProfile === name) setCodeCfg({ envProfile: '' })
    await refetch()
  }
  async function predeterminado(name) {
    try { await axios.post(`/api/code/env-profiles/${encodeURIComponent(fid())}/${encodeURIComponent(name)}/default`) } catch (e) { setMsg(envpErr(e?.response?.data, t)) }
    await refetch()
  }

  return (
    <Show when={fid()}>
      <section class="envp" data-testid="env-profiles" aria-label={t('envp.title')}>
        <div class="envp-item"><b>{t('envp.title')}</b><span class="thr-note">{t('envp.sub')}</span></div>
        <Show when={(data()?.profiles || []).length} fallback={<p class="thr-note">{t('envp.empty')}</p>}>
          <ul class="envp-list">
            <For each={data()?.profiles || []}>{(p) => (
              <li class="envp-item">
                <label><input type="radio" name="envp-use" checked={using() === p.name} onChange={() => setCodeCfg({ envProfile: p.name })} /> <b>{p.name}</b></label>
                <span class="thr-chip">{t('envp.rt_' + p.runtime)}</span>
                <Show when={p.network === 'off'}><span class="thr-chip">{t('envp.net_off')}</span></Show>
                <span class={`thr-chip ${p.ready ? 'st-review_ready' : 'st-blocked'}`}>{t(p.ready ? 'envp.ready' : (p.setup_stale ? 'envp.stale' : 'envp.not_ready'))}</span>
                <Show when={p.default}><span class="thr-chip">{t('envp.default')}</span></Show>
                <span class="thr-row">
                  <button class="ui-btn xs" onClick={() => setEdit(profileForm(p))}>{t('envp.edit')}</button>
                  <Show when={!p.default}><button class="ui-btn xs" onClick={() => predeterminado(p.name)}>{t('envp.make_default')}</button></Show>
                  <Show when={(p.setup || []).length}>
                    <Show when={ask() === p.name} fallback={<button class="ui-btn xs" disabled={!!busy()} onClick={() => setAsk(p.name)}>{t('envp.setup')}</button>}>
                      <span class="thr-note">{t('envp.setup_q')}</span>
                      <button class="ui-btn xs primary" onClick={() => preparar(p.name)} data-testid="envp-setup-yes">{t('envp.setup_yes')}</button>
                      <button class="ui-btn xs" onClick={() => setAsk('')}>{t('thr.cancel')}</button>
                    </Show>
                  </Show>
                  <button class="ui-btn xs" onClick={() => quitar(p.name)}>{t('envp.delete')}</button>
                </span>
                <Show when={busy() === 'setup:' + p.name}><span class="thr-note" aria-live="polite">{t('envp.running')}</span></Show>
              </li>
            )}</For>
          </ul>
        </Show>
        <Show when={out()}>
          <div class="thr-card" aria-live="polite">
            <b>{t(out().ok ? 'envp.setup_ok' : 'envp.setup_fail')} · {out().name}</b>
            <For each={out().steps || []}>{(s) => <div><code>{s.cmd}</code> · {s.timeout ? t('code.term_timeout') : `${t('code.term_exit')} ${s.exit_code}`}<Show when={s.output}><pre class="thr-pre">{s.output}</pre></Show></div>}</For>
          </div>
        </Show>
        <Show when={edit()} fallback={<div><button class="ui-btn sm" onClick={() => setEdit(profileForm(null))} data-testid="envp-new">{t('envp.new')}</button></div>}>
          <div class="envp-form" role="group" aria-label={t('envp.edit')}>
            <input value={edit().name} disabled={!edit().isNew} placeholder={t('envp.name_ph')} aria-label={t('envp.name_ph')} onInput={(e) => setEdit({ ...edit(), name: e.currentTarget.value })} />
            <label>{t('envp.runtime')}
              <select value={edit().runtime} onChange={(e) => setEdit({ ...edit(), runtime: e.currentTarget.value })}>
                <For each={data()?.runtimes || [{ name: 'local', available: true }]}>{(r) => <option value={r.name} disabled={!r.available}>{t('envp.rt_' + r.name)}</option>}</For>
              </select></label>
            <label><input type="checkbox" checked={edit().network === 'off'} onChange={(e) => setEdit({ ...edit(), network: e.currentTarget.checked ? 'off' : 'inherit' })} /> {t('envp.net_off_d')}</label>
            <label>{t('envp.vars')}<textarea rows="3" value={edit().vars} placeholder="NODE_ENV=test" onInput={(e) => setEdit({ ...edit(), vars: e.currentTarget.value })} /></label>
            <p class="thr-note">{t('envp.vars_note')}</p>
            <label>{t('envp.setup_cmds')}<textarea rows="3" value={edit().setup} placeholder="npm ci" onInput={(e) => setEdit({ ...edit(), setup: e.currentTarget.value })} /></label>
            <div class="thr-row"><button class="ui-btn sm primary" disabled={!edit().name.trim() || busy() === 'save'} onClick={guardar}>{t('envp.save')}</button>
              <button class="ui-btn sm" onClick={() => setEdit(null)}>{t('thr.cancel')}</button></div>
          </div>
        </Show>
        <Show when={msg()}><p class="thr-err" role="alert">{msg()}</p></Show>
      </section>
    </Show>
  )
}
