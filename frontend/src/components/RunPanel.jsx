/**
 * RunPanel.jsx — panel «Ejecutar» del dock de Code (CODE-01; antes era la página «Codex»).
 * Editor mínimo para probar un fragmento: elige lenguaje, ejecútalo y ve la salida en vivo.
 * Escribe código, elige lenguaje, ejecútalo y ve la salida en vivo.
 * Usa /api/sandbox/run. El aislamiento real depende del equipo: lo dice /api/sandbox/state y se muestra tal cual.
 */
import { createSignal, onMount, onCleanup, For, Show } from 'solid-js'
import axios from 'axios'
import hljs from 'highlight.js/lib/core'
import python from 'highlight.js/lib/languages/python'
import javascript from 'highlight.js/lib/languages/javascript'
import typescript from 'highlight.js/lib/languages/typescript'
import bash from 'highlight.js/lib/languages/bash'
import powershell from 'highlight.js/lib/languages/powershell'
import ruby from 'highlight.js/lib/languages/ruby'
import php from 'highlight.js/lib/languages/php'
import go from 'highlight.js/lib/languages/go'
import rust from 'highlight.js/lib/languages/rust'
import lua from 'highlight.js/lib/languages/lua'
import perl from 'highlight.js/lib/languages/perl'
import r from 'highlight.js/lib/languages/r'
import 'highlight.js/styles/atom-one-dark.css'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'

hljs.registerLanguage('python', python)
hljs.registerLanguage('javascript', javascript)
hljs.registerLanguage('typescript', typescript)
hljs.registerLanguage('bash', bash)
hljs.registerLanguage('powershell', powershell)
hljs.registerLanguage('ruby', ruby)
hljs.registerLanguage('php', php)
hljs.registerLanguage('go', go)
hljs.registerLanguage('rust', rust)
hljs.registerLanguage('lua', lua)
hljs.registerLanguage('perl', perl)
hljs.registerLanguage('r', r)

const SNIPPETS = {
  python: '# Python\nfor i in range(5):\n    print(f"Línea {i}")\n',
  javascript: '// JavaScript\nfor (let i = 0; i < 5; i++) {\n  console.log(`Línea ${i}`)\n}\n',
  typescript: '// TypeScript\nconst nums: number[] = [1,2,3,4,5]\nnums.forEach(n => console.log(`Línea ${n}`))\n',
  bash: '# Bash\nfor i in 1 2 3 4 5; do\n  echo "Línea $i"\ndone\n',
  powershell: '# PowerShell\n1..5 | ForEach-Object { Write-Output "Línea $_" }\n',
  ruby: '# Ruby\n(1..5).each { |i| puts "Línea #{i}" }\n',
  php: '<?php\nfor ($i = 1; $i <= 5; $i++) {\n  echo "Línea $i\\n";\n}\n',
  go: '// Go\npackage main\nimport "fmt"\nfunc main() {\n  for i := 1; i <= 5; i++ {\n    fmt.Printf("Línea %d\\n", i)\n  }\n}\n',
  rust: '// Rust\nfn main() {\n  for i in 1..=5 {\n    println!("Línea {}", i);\n  }\n}\n',
  lua: '-- Lua\nfor i = 1, 5 do\n  print("Línea " .. i)\nend\n',
  perl: '# Perl\nforeach my $i (1..5) {\n  print "Línea $i\\n";\n}\n',
  r: '# R\nfor (i in 1:5) {\n  cat("Línea", i, "\\n")\n}\n',
}

const LANG_LABEL = {
  python: 'Python', javascript: 'JavaScript', typescript: 'TypeScript', bash: 'Bash',
  powershell: 'PowerShell', ruby: 'Ruby', php: 'PHP', go: 'Go', rust: 'Rust',
  lua: 'Lua', perl: 'Perl', r: 'R',
}


export default function RunPanel() {
  const ALL_LANGS = Object.keys(LANG_LABEL)   // todos los soportados (orden fijo)
  const [avail, setAvail]     = createSignal({})   // { python: true, go: false, ... }
  const [lang, setLang]       = createSignal('python')
  const [code, setCode]       = createSignal(SNIPPETS.python)
  const [running, setRunning] = createSignal(false)
  const [result, setResult]   = createSignal(null)
  const [history, setHistory] = createSignal([])   // ejecuciones previas
  const [menuOpen, setMenuOpen] = createSignal(false)
  const [menuClosing, setMenuClosing] = createSignal(false)
  const [pm, setPm] = createSignal(null)                  // gestor de paquetes del sistema (winget, brew, apt) o null
  const [meta, setMeta] = createSignal({})               // id → { installable, url }
  const [job, setJob] = createSignal(null)               // instalación en curso o la última terminada
  let pollTimer = null
  onCleanup(() => clearTimeout(pollTimer))

  // Lista a renderizar: SIEMPRE todos los lenguajes; available marca si hay intérprete
  const langs = () => ALL_LANGS.map(id => ({ id, available: avail()[id] !== false, ...(meta()[id] || {}) }))

  async function refreshLangs() {
    try {
      const r = await axios.get('/api/sandbox/languages')
      const map = {}, m = {}
      for (const l of (r.data.languages || [])) { map[l.id] = l.available !== false; m[l.id] = { installable: !!l.installable, url: l.url } }
      setAvail(map); setMeta(m); setPm(r.data.package_manager || null)
    } catch { setAvail(a => (Object.keys(a).length ? a : { python: true, javascript: true, bash: true })) }
  }
  onMount(refreshLangs)

  function openMenu() { setMenuClosing(false); setMenuOpen(true) }
  function closeMenu() {
    if (!menuOpen() || menuClosing()) return
    setMenuClosing(true)
    setTimeout(() => { setMenuOpen(false); setMenuClosing(false) }, 230)
  }
  const onDocDown = (e) => { if (menuOpen() && !e.target.closest?.('.lang-menu-wrap')) closeMenu() }
  onMount(() => { document.addEventListener('mousedown', onDocDown); onCleanup(() => document.removeEventListener('mousedown', onDocDown)) })

  function changeLang(l) {
    setLang(l)
    // Solo cambia el snippet si el editor está en un snippet por defecto (no pisar trabajo del usuario)
    if (Object.values(SNIPPETS).includes(code())) setCode(SNIPPETS[l] || '')
  }

  // En escritorio window.open no hace nada: se abre con el navegador del sistema.
  const abrirWeb = (url) => axios.post('/api/system/open-url', { url }).catch(() => window.open(url, '_blank', 'noopener,noreferrer'))

  // Elegir un lenguaje: si ya hay intérprete se usa; si falta y se puede instalar, empieza la instalación (un solo clic).
  function pick(l) {
    changeLang(l.id)
    closeMenu()
    // SEC-02: elegir un lenguaje no instala nada. La instalación se pide con su botón y se confirma viendo el comando.
  }

  // Primer paso: el backend propone el comando exacto (needs_confirmation). Segundo paso: el usuario lo confirma.
  async function startInstall(id, confirmado) {
    if (confirmado) setJob({ id: null, language: id, status: 'running', stage: 'start', pct: 0, exact: false, lines: [] })
    try {
      const d = (await axios.post('/api/sandbox/install-jobs', confirmado ? { language: id, confirm: true, command: confirmado } : { language: id })).data
      if (d.needs_confirmation) { setJob({ language: id, status: 'confirm', command: d.command, package_manager: d.package_manager, package: d.package, url: d.url }); return }
      if (d.already) { await refreshLangs(); setJob(null); return }
      if (d.manual) { setJob({ language: id, status: 'error', message: 'manual', url: d.url }); abrirWeb(d.url); return }
      setJob({ ...d, language: id })
      poll(d.job_id || d.id)
    } catch (e) {
      const d = e?.response?.data
      // SEC-02: 409 = el comando confirmado no era el propuesto; se vuelve a enseñar el comando bueno, sin ejecutar nada.
      if (e?.response?.status === 409 && d?.needs_confirmation) { setJob({ language: id, status: 'confirm', command: d.proposed_command || d.command, package_manager: d.package_manager, package: d.package, url: d.url, mismatch: true }); return }
      setJob({ language: id, status: 'error', message: 'failed' })
    }
  }

  function poll(jobId) {
    clearTimeout(pollTimer)
    pollTimer = setTimeout(async () => {
      try {
        const d = (await axios.get(`/api/sandbox/install-jobs/${jobId}`)).data
        setJob(d)
        if (d.status === 'running') return poll(jobId)
        await refreshLangs()
      } catch { poll(jobId) }                         // el servidor pudo estar ocupado un instante
    }, 600)
  }

  async function cancelInstall() {
    const j = job()
    if (!j?.id) return
    try { await axios.delete(`/api/sandbox/install-jobs/${j.id}`) } catch { /* el siguiente sondeo lo refleja */ }
  }

  const stageLabel = (j) => t('codex.stage_' + (j?.stage || 'start'))
  const jobNote = (j) => {
    if (!j || j.status === 'running') return ''
    if (j.status === 'confirm') return j.package_manager || ''
    if (j.status === 'done') return j.available_now ? t('codex.installed_now').replace('{lang}', LANG_LABEL[j.language]) : t('codex.install_restart')
    if (j.status === 'cancelled') return t('codex.cancelled')
    if (j.message === 'sudo') return t('codex.err_sudo')
    if (j.message === 'manual') return t('codex.install_manual')
    if (j.message === 'restart') return t('codex.install_restart')
    return t('codex.err_failed')
  }

  // SEC-01: qué aislamiento hay de verdad en este equipo (la nota inferior no promete otro).
  const [sbx, setSbx] = createSignal(null)
  axios.get('/api/sandbox/state').then(r => setSbx(r.data)).catch(() => {})

  async function run() {
    setRunning(true)
    setResult(null)
    const started = Date.now()
    try {
      const r = await axios.post('/api/sandbox/run', { code: code(), language: lang(), timeout: 30 })
      setResult(r.data)
      if (r.data?.sandbox) setSbx(r.data.sandbox)
      setHistory(h => [{ lang: lang(), success: r.data.success, ts: Date.now() }, ...h].slice(0, 5))
    } catch (e) {
      setResult({ success: false, stderr: errorMessage(e), stdout: '', elapsed_ms: Date.now() - started })
    }
    setRunning(false)
  }

  // Tab inserta 4 espacios en vez de cambiar de foco
  function onKeyDown(e) {
    if (e.key === 'Tab') {
      e.preventDefault()
      const ta = e.target
      const start = ta.selectionStart, end = ta.selectionEnd
      const v = code()
      setCode(v.slice(0, start) + '    ' + v.slice(end))
      requestAnimationFrame(() => { ta.selectionStart = ta.selectionEnd = start + 4 })
    }
    // Ctrl/Cmd + Enter ejecuta
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); run() }
  }

  const lineCount = () => code().split('\n').length

  // Código resaltado para la capa de debajo (highlight.js)
  const highlighted = () => {
    try {
      const lng = hljs.getLanguage(lang()) ? lang() : 'plaintext'
      const html = hljs.highlight(code(), { language: lng }).value
      return html + '\n'
    } catch {
      // Se inserta con innerHTML: si el resaltado falla, hay que escapar. Sin
      // esto, un fragmento con `<img onerror=...>` se ejecutaría.
      return code().replace(/&/g, '&amp;').replace(/</g, '&lt;')
                   .replace(/>/g, '&gt;') + '\n'
    }
  }

  // Sincronizar scroll entre textarea (encima) y pre resaltado (debajo)
  let preRef, taRef
  function syncScroll() {
    if (preRef && taRef) {
      preRef.scrollTop = taRef.scrollTop
      preRef.scrollLeft = taRef.scrollLeft
    }
  }

  return (
    <div class="panel-page mac-page cdx-page">
      <div class="panel-page-header">
        <div>
          <div class="panel-page-title">{t('pane.tab_run')}</div>
          <div class="panel-page-sub">{t('codex.subtitle')}</div>
        </div>
      </div>

      {/* Selector de lenguaje: un botón que despliega el menú con animación. Si falta el intérprete, elegirlo lo instala. */}
      <div class="lang-menu-wrap cdx-lang">
        <button class="lang-trigger" aria-haspopup="listbox" aria-expanded={menuOpen()} aria-label={`${t('codex.lang_aria')}: ${LANG_LABEL[lang()]}`}
          onClick={() => (menuOpen() ? closeMenu() : openMenu())}>
          <span class="lang-dot" classList={{ ok: avail()[lang()] !== false }} />
          <span class="lang-name">{LANG_LABEL[lang()]}</span>
          <svg class="lang-chev" classList={{ open: menuOpen() && !menuClosing() }} width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>
        </button>
        <Show when={menuOpen()}>
          <div class="lang-menu" classList={{ closing: menuClosing() }} role="listbox" aria-label={t('codex.lang_aria')}
            onKeyDown={(e) => { if (e.key === 'Escape') closeMenu() }}>
            <For each={langs()}>
              {(l) => (
                <button role="option" aria-selected={lang() === l.id} class="lang-opt" classList={{ on: lang() === l.id }} onClick={() => pick(l)}>
                  <span class="lang-dot" classList={{ ok: l.available }} />
                  <span class="lang-opt-name">{LANG_LABEL[l.id]}</span>
                  <span class="lang-opt-state">
                    <Show when={l.available} fallback={
                      <Show when={l.installable} fallback={t('codex.manual')}>
                        {t('codex.install_with').replace('{pm}', pm() || '')}
                      </Show>
                    }>{t('codex.ready')}</Show>
                  </span>
                </button>
              )}
            </For>
          </div>
        </Show>
      </div>

      {/* Progreso de la instalación: visible aunque el menú esté cerrado */}
      <Show when={job()}>
        <div class="lang-job" classList={{ err: job().status === 'error', ok: job().status === 'done' && job().available_now }} role="status" aria-live="polite">
          <div class="lang-job-head">
            <b>{LANG_LABEL[job().language]}</b>
            <Show when={job().status === 'running'} fallback={<span>{jobNote(job())}</span>}>
              <span>{stageLabel(job())}{job().package_manager ? ` · ${job().package_manager}` : ''}</span>
              <span class="lang-job-pct">{job().exact ? `${Math.round(job().pct)} %` : '…'}</span>
              <Show when={job().id}><button class="lang-job-x" onClick={cancelInstall}>{t('codex.cancel')}</button></Show>
            </Show>
            <Show when={job().status !== 'running'}>
              <button class="lang-job-x" onClick={() => setJob(null)} aria-label={t('chat.close')}>×</button>
            </Show>
          </div>
          <Show when={job().status === 'running'}>
            <div class="lang-bar" classList={{ indet: !job().exact }}><span style={{ width: `${job().exact ? job().pct : 100}%` }} /></div>
            <Show when={(job().lines || []).length}><div class="lang-job-log">{job().lines[job().lines.length - 1]}</div></Show>
            <Show when={!job().exact}><div class="lang-job-note">{t('codex.progress_unknown')}</div></Show>
          </Show>
          <Show when={job().status === 'confirm'}>
            <Show when={job().mismatch}><div class="lang-job-note" role="alert">{t('err.install_command_mismatch')}</div></Show>
            <div class="lang-job-note">{t('codex.install_confirm')}</div>
            <Show when={job().package}><div class="lang-job-note">{t('codex.install_package')}: <b>{job().package}</b> · {job().package_manager}</div></Show>
            <pre class="lang-job-log" style="white-space:pre-wrap;user-select:text">{job().command}</pre>
            <div style="display:flex;gap:8px;margin-top:8px">
              <button class="btn btn-primary" style="font-size:var(--fs-sm);padding:6px 12px" onClick={() => startInstall(job().language, job().command)}>{t('codex.install_btn')}</button>
              <button class="btn btn-glass" style="font-size:var(--fs-sm);padding:6px 12px" onClick={() => setJob(null)}>{t('codex.cancel')}</button>
            </div>
          </Show>
          <Show when={job().status === 'error' && (job().url || meta()[job().language]?.url)}>
            <button class="btn btn-glass" style="font-size:var(--fs-sm);padding:5px 12px;margin-top:8px" onClick={() => abrirWeb(job().url || meta()[job().language].url)}>{t('codex.open_site')}</button>
          </Show>
        </div>
      </Show>

      <Show when={avail()[lang()] === false && !job()}>
        <div class="lang-job">
          <div class="lang-job-head"><span style="flex:1">{t('codex.needs_interp').replace('{lang}', LANG_LABEL[lang()])}</span>
            <Show when={meta()[lang()]?.installable} fallback={<Show when={meta()[lang()]?.url}><button class="btn btn-glass" style="font-size:var(--fs-sm);padding:5px 12px" onClick={() => abrirWeb(meta()[lang()].url)}>{t('codex.open_site')}</button></Show>}>
              <button class="btn btn-primary" style="font-size:var(--fs-sm);padding:6px 12px" onClick={() => startInstall(lang())}>{t('codex.install_btn')}</button>
            </Show>
          </div>
        </div>
      </Show>

      {/* Editor */}
      <div class="cdx-win">
        <div class="cdx-bar">
          <div class="cdx-dots" aria-hidden="true"><i class="r" /><i class="y" /><i class="g" /></div>
          <span class="cdx-file">script{lang()==='python'?'.py':lang()==='javascript'?'.js':'.sh'}</span>
          <span class="cdx-count">{t('cdx.lines').replace('{n}', lineCount())}</span>
        </div>
        <div class="codex-editor">
          {/* Capa de resaltado (debajo) */}
          <pre ref={preRef} aria-hidden="true"
            style="margin:0;padding:16px;font-family:var(--font-mono);font-size:var(--fs-base);line-height:1.6;tab-size:4;white-space:pre;overflow:auto;position:absolute;inset:0;pointer-events:none;color:var(--text-1)"
          ><code class={`language-${lang()} hljs`} innerHTML={highlighted()} /></pre>
          {/* Textarea transparente (encima) */}
          <textarea
            ref={taRef}
            value={code()}
            onInput={e => setCode(e.target.value)}
            onKeyDown={onKeyDown}
            onScroll={syncScroll}
            spellcheck={false}
            style="width:100%;min-height:300px;background:transparent;border:none;outline:none;resize:none;padding:16px;font-family:var(--font-mono);font-size:var(--fs-base);line-height:1.6;letter-spacing:0;color:transparent;caret-color:var(--text-1);tab-size:4;white-space:pre;overflow:auto;position:relative;z-index:1"
          />
        </div>
      </div>

      {/* Acciones */}
      <div class="cdx-actions">
        <button class="mac-btn primary" onClick={run} disabled={running()}>
          <Show when={!running()} fallback={<><span class="spin" /> {t('cdx.running')}</>}>
            <svg width="11" height="11" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M4 2.6v10.8a.5.5 0 0 0 .76.43l8.7-5.4a.5.5 0 0 0 0-.86l-8.7-5.4A.5.5 0 0 0 4 2.6z"/></svg>
            {t('cdx.run').replace('▶ ', '')}
          </Show>
        </button>
        <span class="cdx-hint">{t('cdx.or_press')} <kbd>Ctrl/Cmd + Enter</kbd></span>
      </div>

      {/* Resultado */}
      <Show when={result()}>
        <div class="cdx-win cdx-result anim-spring" classList={{ ok: result().success, bad: !result().success }}>
          <div class="cdx-bar">
            <span class="cdx-status">{result().success ? t('js.exec_ok') : t('js.exec_err')}</span>
            <span class="cdx-count">{result().elapsed_ms} ms</span>
          </div>
          <div class="cdx-out">
            <Show when={result().stdout}>
              <div class="cdx-cap">{t('cdx.output')}</div>
              <pre>{result().stdout}</pre>
            </Show>
            <Show when={result().stderr}>
              <div class="cdx-cap err">{t('common.errors')}</div>
              <pre class="err">{result().stderr}</pre>
            </Show>
            <Show when={!result().stdout && !result().stderr}>
              <div class="cdx-none">{t('ui2.no_output')}</div>
            </Show>
          </div>
        </div>
      </Show>

      {/* Aviso de seguridad */}
      <div class="cdx-note" data-sandbox={sbx()?.kind || ''}>
        {t(sbx() ? (sbx().isolated ? 'cdx.sandbox_isolated' : (sbx().network_blocked ? 'cdx.sandbox_partial' : 'cdx.sandbox_none')) : 'cdx.sandbox_note')}
      </div>
    </div>
  )
}
