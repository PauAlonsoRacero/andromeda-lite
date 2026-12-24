/**
 * session.js — la petición que se está escribiendo en un entorno: texto, archivos, dictado, acciones rápidas y envío. La comparten la barra
 * que abre «Pregunta a Andromeda» y la conversación lateral, así que lo escrito en una aparece en la otra.
 */
import { createSignal, createEffect, onCleanup } from 'solid-js'
import { toast } from '../../components/Toaster.jsx'
import { startRecording, transcribe } from '../../services/voice.js'
import { t, lang } from '../../stores/i18n.js'
import { forcedModel } from '../../stores/activeModel.js'
import { envPrivate } from '../../stores/artifactCreate.js'
import { startFileText, classifyStartFile, importFile, importSummary, toBase64 } from '../../services/artifactshell.js'
import { sendFromEnv, cancelFromEnv, envBusy, envRun, envMessages } from './cochatRuntime.js'
import { runUtility } from './envutils.js'
import { activeSelection } from './selstate.js'
import { ta } from './art2Text.js'
import { call } from '../studio/studio.js'
import { SOURCES_MAX, canGround, textLength, dataLength, partsLine } from './sources.js'

/** `art()` → artefacto abierto; `propose(ops, base)` aplica una propuesta; `answerer()` → el entorno contesta él mismo a una pregunta (datos). */
/** … `plan({ask, files})` abre el esquema en vez de crear directamente, si la persona lo ha pedido. */
export function createEnvSession({ art, propose, answerer, plan }) {
  const [ask, setAsk] = createSignal('')
  const [files, setFiles] = createSignal([])            // [{name, text} | {name, data, size, parts}]
  const [grounded, setGrounded] = createSignal(false)   // solo con lo que dicen los archivos, con cita
  const [notice, setNotice] = createSignal('')
  const [reading, setReading] = createSignal('')
  const [voice, setVoice] = createSignal('')
  const [sending, setSending] = createSignal(false)
  const [planFirst, setPlanFirst] = createSignal(false)
  const [result, setResult] = createSignal(null)        // último mensaje de Andromeda, para verlo sin abrir la conversación
  const [util, setUtil] = createSignal(null)            // {id, text, ops, preview, busy, error}
  let recorder, disposed = false
  const cancelVoice = () => { recorder?.cancel(); recorder = null; setVoice('') }
  onCleanup(() => { disposed = true; cancelVoice() })
  createEffect(() => { if (envPrivate()) cancelVoice() })
  createEffect((before) => { const id = art().id; if (before && before !== id) { setUtil(null); setResult(null); setAsk(''); setFiles([]); setGrounded(false); setNotice('') } return id })
  const running = () => sending() || envBusy(art().id)

  const dictate = async () => {
    if (envPrivate()) return
    setNotice('')
    try {
      if (!recorder) {
        setVoice('starting')
        const r = await startRecording()
        if (disposed || envPrivate() || voice() !== 'starting') return r.cancel()
        recorder = r
        setVoice('listening')
        return
      }
      setVoice('transcribing')
      const audio = await recorder.stop()
      recorder = null
      if (disposed || voice() !== 'transcribing') return
      const text = await transcribe(audio, lang())
      if (disposed || voice() !== 'transcribing') return
      if (text) setAsk((v) => [v, text].filter(Boolean).join(' '))
      else setNotice(t('voice.nothing'))
      setVoice('')
    } catch (e) {
      cancelVoice()
      setNotice(t(e.name === 'NotAllowedError' ? 'voice.denied' : 'voice.error'))
    }
  }

  /** Archivos: acompañan a la petición. Con `open` («Empezar desde un archivo»), docx, pdf, pptx y xlsx se abren como artefacto nuevo. */
  const attach = async (list, { open = false } = {}) => {
    setNotice('')
    let imported = false, total = textLength(files()), bytes = dataLength(files())
    const out = []
    for (const f of Array.from(list || []).slice(0, 20)) {
      const cls = classifyStartFile(f.name, f.size)
      if (cls.mode === 'import' && !open && art().type !== 'data') {
        if (bytes + f.size > SOURCES_MAX) { setNotice(ta('gen.src_big', { file: f.name })); continue }
        try {
          setReading(f.name)
          const data = toBase64(await f.arrayBuffer())
          const { parts } = await call('/sources', { name: f.name, data })
          out.push({ name: f.name, data, size: f.size, parts: partsLine(parts, ta) }); bytes += f.size
        } catch (e) { setNotice(`${f.name}: ${e.message}`) } finally { setReading('') }
        continue
      }
      if (cls.mode === 'import') {
        try {
          const rep = await importFile(f)
          imported = true
          const sm = importSummary(rep.report)
          toast.success(`${ta('art2.imported')} ${rep.artifact?.title || f.name}${sm.dropped || sm.warnings ? ` · ${sm.dropped} / ${sm.warnings}` : ''}`)
          if (rep.artifact?.id) window.dispatchEvent(new CustomEvent('andromeda:art-open', { detail: { id: rep.artifact.id } }))
        } catch (e) { setNotice([t('uic.file_type'), e?.detail || e?.code].filter(Boolean).join(' · ')); return }
        continue
      }
      if (cls.mode !== 'text') continue
      const r = startFileText(f.name, await f.text())
      if (r.text && total + r.text.length <= 200_000) { out.push({ name: f.name, text: r.text }); total += r.text.length }
    }
    if (!out.length && !imported && !notice()) setNotice(t('uic.file_type'))
    setFiles([...files(), ...out].slice(0, 20))
  }

  /** `quick` = una acción rápida sobre lo seleccionado: se envía tal cual y lo que hubiera escrito en la caja se queda. */
  const send = async (quick) => {
    const rapida = typeof quick === 'string'
    const text = rapida ? quick : ask().trim(), adj = rapida ? [] : files(), target = art()
    const strict = !rapida && grounded() && canGround(target.type, adj)
    if ((!text && !adj.length) || envPrivate() || running()) return
    const body = text || t(`uic.hint_${target.type}`)
    setNotice(''); setResult(null); setUtil(null)
    if (!rapida && planFirst() && plan) { setAsk(''); setFiles([]); setPlanFirst(false); plan({ ask: body, files: adj }); return }
    if (!adj.length && answerer()?.(body)) { setAsk(''); return }
    const sel = activeSelection()
    setSending(true)
    if (!rapida) { setAsk(''); setFiles([]) }
    const back = () => { if (rapida) return; if (!ask()) setAsk(text); if (!files().length) setFiles(adj) }
    try {
      const r = await sendFromEnv(target, body, { selection: sel?.ref || null, snippet: sel?.snippet || '', files: adj.map(({ name, text: tx, data }) => (data ? { name, data } : { name, text: tx })), extra: strict ? { grounded: true } : {} })
      if (!r.ok) {
        back()
        setNotice(r.reason === 'other_tab' ? ta('art2.busy_other') : r.reason === 'no_model' ? ta('art2.no_model') : String(r.reason))
      } else {
        if (r.cancelled) back()
        if (art().id === target.id) setResult(envMessages(target.id).at(-1) || null)
      }
    } catch (e) { setNotice(String(e.message || e)); back() } finally { setSending(false) }
  }

  const useUtility = async (id) => {
    if (util()?.busy || envPrivate()) return
    setResult(null); setUtil({ id, busy: true, text: '' })
    const a = art(), sel = activeSelection()
    try {
      const r = await runUtility(a.id, id, { selection: a.type === 'sheet' ? '' : sel?.snippet || '', target: sel?.ref || null, model: forcedModel() || '', lang: lang() })
      if (art().id === a.id) setUtil({ id, ...r })
    } catch (e) { setUtil({ id, error: String(e?.message || 'error') }) }
  }
  const applyUtility = async () => {
    const u = util()
    if (!u || u.applying) return
    if (!u.ops) { setAsk(`${ta('art2.util_apply_prompt')}\n\n${u.text}`); setUtil(null); return }
    setUtil({ ...u, applying: true })
    if (await propose(u.ops, u.base)) { setUtil(null); toast.success(ta('art2.util_applied')) } else setUtil({ ...u, applying: false })
  }
  return { ask, setAsk, planFirst, setPlanFirst, grounded, setGrounded, reading, files, setFiles, attach, notice, setNotice, voice, dictate, send, running, run: () => envRun(art().id), messages: () => envMessages(art().id),
    cancel: () => cancelFromEnv(art().id), result, setResult, util, setUtil, useUtility, applyUtility }
}
