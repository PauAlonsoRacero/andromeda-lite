import { fetchChatModels } from '../services/chatModels.js'
import '../styles/Chat.css'
import { approvalWipe } from '../services/approvalWipe.js'
import { t as t17 } from './../stores/i18n.js'
import { attachPanel as attachPowerPanel } from '../services/panel16.js'
import { restoreIntent } from '../services/restoreIntent.js'
import { parseBusy } from '../services/folderBusy.js'
import NextStepChips from './NextStepChips.jsx'   // NEW-02: siguiente paso útil
import ActivityStrip from './ActivityStrip.jsx'
import RunInspector from './RunInspector.jsx'
import { playSound } from '../services/sound.js'
import { createSignal, For, Show, createEffect, onCleanup, onMount, createMemo, untrack, lazy, Suspense } from 'solid-js'
import { setForcedModel } from '../stores/activeModel.js'
import { boostLevel, takeBoost } from '../services/powerBoost.js'
import { setInstallSuggestion, installSuggestion } from '../services/installSuggest.js'
import InstallSuggestPopup from './InstallSuggestPopup.jsx'
const CodeStart = lazy(() => import('./CodeStart.jsx'))          // 13-dic (rendimiento): fuera del bundle inicial
import ItemMenu from './ItemMenu.jsx'
import { shouldAttachPaste, clampPaste, enqueue, dequeue, editQueued, takeQueued, saveQueue, loadQueue } from '../services/composer.js'
import GoalBar from './GoalBar.jsx'   // CC-13
import { tp } from '../services/pmnText.js'
import { estimateBody, warningParts } from '../services/cachePenalty.js'   // CC-24
import { matchCommands, actionOf, ccSlashOf, mentionAt, applyMention, helpText, isMcpPrompt, mcpInitialValues, mcpCanSubmit, mcpRequestBody, mcpDraftText } from '../services/slash.js'
import { notes, submitNote, discardNote } from '../services/liveNotes.js'
import axios from 'axios'
import { CREATE_ENTRIES, requestCreate } from '../stores/artifactCreate.js'
import { openResearch } from '../stores/research.js'
import { rewriteText } from '../services/rewriteText.js'
import { errorMessage } from '../services/errors.js'
import { openStream } from '../services/sse.js'
import { openConvert } from '../stores/convert.js'
import { activeConvId, isRequestLive, attachThumbnails,
  chatState, streamContent, addUserMessage, startAssistantMessage, activeProject, popLastTurn, beginEdit,
  appendThinking, pendingPrompt, setPendingPrompt, sendRequest, setSendRequest, imagenesCompletas, planRun, setPlanRun,
  appendToken, finalizeMessage, failMessage, clearMessages, newConversation,
  showPlaceholder, streamPlaceholder, conversations,
} from '../stores/chat.js'
import { styleFields } from '../services/sessionmenu.js'
import { networkEgress, voiceMode, setVoiceMode, ttsVoice, ttsRate, ttsEngine, responseStyle, styleCustom, followUps, customInstructions } from '../stores/settings.js'
import { micAvailable, startRecording, transcribe, stopSpeaking, voiceStatus } from '../services/voice.js'
import { on, SYSTEM_CHANGED } from '../stores/events.js'
import OrbitIcon from './OrbitIcon.jsx'
const TurnRail = lazy(() => import('./TurnRail.jsx'))
const MessageBubble = lazy(() => import('./MessageBubble.jsx'))
import { windowStart, expandAnchor } from '../services/msgwindow.js'
import TraceViewer from './TraceViewer.jsx'
const ChatSettings = lazy(() => import('./ChatSettings.jsx'))          // 13-dic (rendimiento): solo se abre al pulsar; fuera del bundle inicial
const PromptLibrary = lazy(() => import('./PromptLibrary.jsx'))          // 13-dic (rendimiento): solo se abre al pulsar; fuera del bundle inicial
const ExportButton = lazy(() => import('./ExportButton.jsx'))          // 13-dic (rendimiento): fuera del bundle inicial
const AgentSteps = lazy(() => import('./AgentSteps.jsx'))          // 13-dic (rendimiento): solo en respuestas del agente
import { refreshSession, toggleSidePanel } from '../stores/sidepanel.js'
import { agentMode, setAgentMode, runAgent, orphanJob, cancelAgent, codeCfg, setCodeCfg, agentRun, clearFinishedAgent } from '../stores/agent.js'
import { threadRows, revealThread } from '../stores/codeThreads.js'
import { stateKey as threadStateKey } from '../services/threads.js'
import { codeHistory, sessionWork, toCompact, compactOf, saveCompact } from '../services/codeSession.js'
import { codeCatalog, codeSlashOf, runCodeCommand } from '../services/codeCommands.js'
import { openCodePane } from '../stores/codePane.js'
import { folders } from '../stores/codeFolders.js'
import { teamMeta } from '../services/agentTeam.js'
import { codeJobOptions, pickFolder } from '../widgets/codeMode.js'
import { detectLocalPaths, covered, attachedFor, attach, detach, grant as grantFolder, jobOptions as folderJobOptions, baseName } from '../services/folderAccess.js'   // UI7-ACC
import ImageUpload from './ImageUpload.jsx'
import InterruptedCard from './InterruptedCard.jsx'
const CodeBusyNotice = lazy(() => import('./CodeBusyNotice.jsx'))            // ACC-03: «carpeta en uso por…» (fuera del bundle inicial)
const CodeComposerBar = lazy(() => import('./CodeComposerBar.jsx'))          // 13-dic (rendimiento): fuera del bundle inicial   // Code: entorno · carpeta · modelo · permisos bajo el compositor (como Claude Code)
import StylePicker from './StylePicker.jsx'
import { approvedPluginStyleIds } from '../stores/pluginstyles.js'
import { cycle, handleCycleKey, labelKey, descKey } from '../services/permmode.js'
import { proposalOf } from '../services/plancard.js'
import { appMode } from '../stores/appMode.js'
import { memoryModeField } from '../stores/memorymode.js'
import { health } from '../stores/hardware.js'
import { isPro } from '../stores/edition.js'
import { t, lang } from '../stores/i18n.js'
import Icon from './Icon'

import { isImeComposing } from '../services/keymap.js'
import { pushHistory, startNav, prev as histPrev, next as histNext, searchBack, canNavigate, saveHistory, loadHistory, saveDraft, loadDraft, clearDraft } from '../services/prompthistory.js'   // CC-27

// Pool de sugerencias (traducido). Se eligen 4 al azar por sesión y se
// recalculan si cambia el idioma.
const SUGGESTION_KEYS = Array.from({ length: 30 }, (_, i) => `sug.${i + 1}`)
/** 4 sugerencias al azar, sin repetir las que ya están en pantalla. Barajado
 *  Fisher-Yates: el anterior (sort con Math.random) está sesgado y repetía. */
function pickSuggestions(evitar = []) {
  const pool = SUGGESTION_KEYS.filter(k => !evitar.includes(k))
  for (let i = pool.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [pool[i], pool[j]] = [pool[j], pool[i]]
  }
  return pool.slice(0, 4)
}


/** Reduce una imagen (data URL) a ~480 px en JPEG para guardarla en el chat. */
function miniatura(dataUrl, max = 960) {
  return new Promise(resolve => {
    try {
      const img = new Image()
      img.onload = () => {
        const k = Math.min(1, max / Math.max(img.width, img.height))
        const c = document.createElement('canvas')
        c.width = Math.round(img.width * k); c.height = Math.round(img.height * k)
        c.getContext('2d').drawImage(img, 0, 0, c.width, c.height)
        resolve(c.toDataURL('image/jpeg', 0.8))
      }
      img.onerror = () => resolve(dataUrl)
      img.src = dataUrl
    } catch { resolve(dataUrl) }
  })
}

const activeConv = () => conversations().find(c => c.id === activeConvId())   // CODE-09: estilo/vista propios de la sesión

// La navegación desmonta Chat, pero no cancela sus solicitudes.
const [cancelMap, setCancelMap] = createSignal({})

export default function Chat(props) {
  const agentOn = () => props.codeView || agentMode()        // en la pestaña Code el agente va siempre activo
  let inputRef, endRef
  // Mantener los objetivos quietos mientras se leen o se navega con teclado.
  const [sugKeys, setSugKeys] = createSignal(pickSuggestions())
  const quickPrompts = createMemo(() => { lang(); return sugKeys().map(k => t(k)) })
  // 16-dic: «Detener» es de cada conversación (cambiar de chat no deja el botón de otra respuesta ni la cancela).
  const convKey = (c = activeConvId()) => c || 'nueva'
  const cancelFn = () => cancelMap()[convKey()] || null
  const setCancelFor = (conv, fn) => { const m = { ...cancelMap() }; if (fn) m[convKey(conv)] = fn; else delete m[convKey(conv)]; setCancelMap(m) }
  const setCancelFn = (v) => setCancelFor(activeConvId(), typeof v === 'function' ? v(cancelFn()) : v)
  createEffect(() => {
    const card = installSuggestion()
    if (card?.preflight && card.conv !== activeConvId()) {
      card.onDone('later')
      setInstallSuggestion(null)
    }
  })
  const [folderBusy, setFolderBusy] = createSignal(null)       // ACC-03: { busy, prompt } cuando otra tarea escribe en la carpeta
  const [activities, setActivities] = createSignal({})
  const runState = () => activities()[convKey()]
  function setActivity(conv, state) {
    setActivities(prev => {
      const next = { ...prev }
      if (state) next[convKey(conv)] = state
      else delete next[convKey(conv)]
      return next
    })
  }      // P60: estado de la ejecución derivado de sus eventos
  const [showCfg, setShowCfg]         = createSignal(false)
  // Cierre animado del panel de potencia: se marca "cerrando" y se desmonta al
  // terminar la animación (antes desaparecía de golpe).
  const [cfgClosing, setCfgClosing]   = createSignal(false)
  // `cfgIn` gobierna la animación: el contenido se monta cerrado y un frame después pasa a abierto (así la transición se ve);
  // al cerrar pasa a false y se desmonta cuando termina.
  const [cfgIn, setCfgIn]             = createSignal(false)
  const openCfg = () => {
    setShowCfg(true)
    requestAnimationFrame(() => requestAnimationFrame(() => { if (showCfg()) setCfgIn(true) }))
  }
  const closeCfg = () => {
    if (!showCfg() || cfgClosing()) return
    setCfgClosing(true); setCfgIn(false)
    setTimeout(() => { setShowCfg(false); setCfgClosing(false) }, 260)
  }
  // Clic fuera del compositor o Escape cierran el panel de potencia (el botón «Power» gestiona su propio clic)
  createEffect(() => {
    if (!showCfg()) return
    const floating = composerEl?.querySelector('.power-pop')
    const trigger = document.querySelector('[data-power-btn]')
    if (floating?.showPopover && trigger) {
      onCleanup(attachPowerPanel(trigger,floating,closeCfg,{placement:'top-end',focus:false}))
      const frame=requestAnimationFrame(()=>requestAnimationFrame(()=>{
        if (!floating.isConnected || !cfgIn()) return
        floating.tabIndex = -1
        ;(floating.querySelector('input:not(:disabled)') || floating).focus({preventScroll:true})
      }))
      onCleanup(()=>cancelAnimationFrame(frame))
      return
    }
    const down = (e) => { if (composerEl && !composerEl.contains(e.target) && !e.target.closest?.('[data-power-btn]')) closeCfg() }
    const key = (e) => { if (e.key === 'Escape') closeCfg() }
    document.addEventListener('pointerdown', down); document.addEventListener('keydown', key)
    onCleanup(() => { document.removeEventListener('pointerdown', down); document.removeEventListener('keydown', key) })
  })
  const [actionMenu, setActionMenu] = createSignal('')
  const plusOpen = () => actionMenu() === 'attach'
  let plusBtn, modesBtn, composerEl
  onMount(() => {
    if (!composerEl) return
    const tools = composerEl.querySelector('.u4-compose')
    if (!tools) return
    let previous = new Map()
    const observer = new ResizeObserver(() => {
      const current = new Map()
      for (const el of tools.querySelectorAll(':scope > button:not([data-send-btn]), :scope > .plus-wrap')) {
        if (!el.offsetWidth) continue
        const x = el.offsetLeft, y = el.offsetTop
        current.set(el,{x,y})
        const last = previous.get(el)
        if (!last || last.y === y || document.body.classList.contains('no-anim') ||
            matchMedia('(prefers-reduced-motion: reduce)').matches) continue
        el.animate?.([{translate:(last.x-x)+'px '+(last.y-y)+'px'},{translate:'0px 0px'}],{duration:180,easing:'ease-out'})
      }
      previous = current
    })
    observer.observe(tools)
    onCleanup(() => observer.disconnect())
  })
  const actionItems = () => plusOpen() ? [
    {id:'attach',glyph:IconPaperclip,label:t('ui13.attach'),sub:[
      {id:'file',icon:'open',label:t('chat.m_files')},
      {id:'folder',label:t('chat.m_folder')},
      ...(!props.codeView ? [{id:'images',glyph:IconImage,label:t('chat.m_images')}] : [])]},
    ...(!props.codeView ? [
      {id:'local',testId:'plus-connect-folder',glyph:IconFolderPlus,label:t('ui7.acc_menu')},
      {id:'create',testId:'plus-create',glyph:IconPlus,label:t('create.title'),sub:CREATE_ENTRIES.map(e =>
        ({id:e.type,testId:`plus-create-${e.type}`,glyph:() => <Icon name={e.icon} size={16} />,label:t(e.key)}))},
      {id:'research',testId:'plus-research',glyph:() => <Icon name="search" size={16} />,label:t('chat.m_research')}] : [{id:'library',glyph:IconBook,label:t('chat.m_prompts')}]),
    ...(activeConvId() && chatState.messages.length ? [{id:'move',glyph:IconSwap,label:props.codeView ? t('conv.move_chat') : t('conv.move_code')}] : [])
  ] : [
    {id:'tools',glyph:IconTools,checkbox:true,checked:agentMode(),label:t(agentMode()?'ag.menu_on':'ag.menu_off')},
    {id:'image',glyph:IconPalette,checkbox:true,checked:imageMode(),label:t(imageMode()?'img.mode_on':'chat.m_image_mode')},
    {id:'voice',glyph:IconSpeaker,checkbox:true,checked:voiceMode(),label:t('vs.read_on')}
  ]
  function pickAction(id, sub) {
    const button = plusOpen() ? plusBtn : modesBtn
    setActionMenu('')
    button?.focus({preventScroll:true})
    if (sub === 'file') fileInputRef?.click()
    if (sub === 'folder') folderInputRef?.click()
    if (id === 'local') conectarCarpeta()
    if (sub === 'images' || id === 'images') { setShowImages(true); closeCfg(); setShowLibrary(false) }
    if (id === 'library') { setShowLibrary(true); closeCfg(); setShowImages(false) }
    if (id === 'create' && sub) requestCreate(sub)
    if (id === 'research') openResearch()
    if (id === 'move') openConvert(activeConvId())
    if (id === 'tools') setAgentMode(!agentMode())
    if (id === 'image') { setVoiceErr(''); setImageMode(!imageMode()) }
    if (id === 'voice') { setVoiceMode(!voiceMode()); if (!voiceMode()) stopSpeaking() }
  }

  const [showLibrary, setShowLibrary] = createSignal(false)
  const [images, setImages]           = createSignal([])
  const [showImages, setShowImages]   = createSignal(false)
  const [files, setFiles]             = createSignal([])       // {name, text}
  const [imageMode, setImageMode]     = createSignal(false)    // «Crear imagen»: el siguiente mensaje genera una imagen
  const [rec, setRec]                 = createSignal(null)     // grabación en curso {stop,cancel}
  const [voiceBusy, setVoiceBusy]     = createSignal(false)    // transcribiendo
  const [voiceErr, setVoiceErr]       = createSignal('')
  // 13-dic: los avisos de voz (p. ej. permiso de micrófono denegado) se van solos a los 6 s, al cambiar de chat y al salir de la pantalla.
  let voiceErrTimer
  createEffect(() => { const m = voiceErr(); clearTimeout(voiceErrTimer); if (m) voiceErrTimer = setTimeout(() => { if (voiceErr() === m) setVoiceErr('') }, 6000) })
  createEffect(() => { activeConvId(); untrack(() => setVoiceErr('')) })
  onCleanup(() => { clearTimeout(voiceErrTimer); setVoiceErr('') })
  const [voiceNeedsModel, setVoiceNeedsModel] = createSignal(false)
  const [queue, setQueue]             = createSignal([])       // mensajes escritos mientras se responde; salen en orden al terminar
  // UX-010: la cola es FIFO y persiste por conversación (nunca en incógnito); se edita, se quita o se envía ya.
  const [editingQ, setEditingQ]       = createSignal(-1)
  let queueConv = null, sendNowText = null
  // CC-27: historial del compositor (↑/↓, Ctrl+R) y borrador por conversación; en incógnito no se guarda nada.
  let histList = loadHistory({ incognito: props.incognito?.() || false }), histNav = startNav(), histFound = -1, draftConv = null
  const histNavigating = () => histNav.idx !== -1
  let histSetting = false
  const histSet = (text) => { if (!inputRef) return; histSetting = true; inputRef.value = text; inputRef.dispatchEvent(new Event('input', { bubbles: true })); histSetting = false; try { inputRef.setSelectionRange(text.length, text.length) } catch { /* sin foco */ } }
  createEffect(() => {                                    // al cambiar de conversación se recupera su borrador (si el cuadro está vacío)
    const conv = activeConvId() || 'nueva'
    if (conv === draftConv) return
    draftConv = conv
    const d = loadDraft(conv, { incognito: untrack(() => props.incognito?.() || false) })
    if (d && inputRef && !inputRef.value) untrack(() => histSet(d))
  })
  createEffect(() => {
    const conv = activeConvId() || 'nueva'
    if (conv !== queueConv) {
      const deNueva = queueConv === 'nueva'              // el primer envío crea la conversación: la cola escrita se conserva
      queueConv = conv
      if (!deNueva) { untrack(() => setQueue(loadQueue(conv, { incognito: props.incognito?.() || false }))); return }
    }
    saveQueue(conv, queue(), { incognito: props.incognito?.() || false })
  })
  const sendQueuedNow = (i) => {
    const { next, queue: rest } = takeQueued(queue(), i)
    if (!next) return
    setQueue(rest)
    if (!chatState.isStreaming) { send(next); return }
    sendNowText = next                                 // se envía en cuanto se detenga la respuesta actual
    const card = installSuggestion()
    if (card?.preflight && card.conv === activeConvId()) { card.onDone('later'); setInstallSuggestion(null) }
    setActivity(activeConvId(), null)
    cancelFn()?.(); setCancelFn(null)
    const last = chatState.messages.at(-1)
    if (last?.streaming) finalizeMessage(last.id, { cancelled: true })
  }
  let fileInputRef, folderInputRef
  const [forceModel, setForceModel]   = createSignal('')      // '' = automático
  createEffect(() => setForcedModel(forceModel()))              // el indicador de Ollama muestra el modelo elegido
  const [ollamaModels, setOllamaModels] = createSignal([])
  onCleanup(on('palette:force-model', (m) => setForceModel(m || '')))   // paleta Ctrl/Cmd+K
  const [chatCfg, setChatCfg]         = createSignal({
    parallel_policy: 'auto', max_parallel: null, specialist_levels: {}
  })

  // Lee archivos seleccionados (archivo suelto o carpeta) como texto y los adjunta.
  // Los binarios grandes se omiten; cada archivo se recorta para no saturar el contexto.
  // Adjuntar archivos o una carpeta. Antes se leía TODO como texto (imágenes y
  // bases de datos incluidas, que llegaban como basura ilegible) y sin límite
  // total: una carpeta grande desbordaba el contexto del modelo.
  const EXT_TEXTO = /\.(txt|md|markdown|html?|css|jsx?|tsx?|json|py|csv|xml|ya?ml|toml|ini|sh|sql|java|c|cpp|h|go|rs|php|rb|vue|svelte|log|tex|rst|env\.example)$/i
  const EXT_IMAGEN = /\.(png|jpe?g|gif|webp|bmp)$/i
  const IGNORAR = /(^|\/)(node_modules|\.git|__pycache__|\.venv|venv|dist|build|\.next|\.cache|\.idea|\.vscode)(\/|$)/
  const MAX_POR_ARCHIVO = 20000
  const MAX_TOTAL = 60000

  async function onPickFiles(fileList) {
    const picked = Array.from(fileList || [])
    const out = []
    const omitidos = []
    let total = files().reduce((n, f) => n + (f.text || '').length, 0)
    for (const f of picked) {
      const nombre = f.webkitRelativePath || f.name
      if (IGNORAR.test(nombre)) continue
      // Imágenes → al modelo de visión, no como texto.
      if (EXT_IMAGEN.test(nombre) && f.size < 8 * 1024 * 1024) {
        const url = await new Promise(res => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = () => res(null); r.readAsDataURL(f) })
        if (url) setImages(prev => [...prev, url].slice(0, 3))
        continue
      }
      if (!EXT_TEXTO.test(nombre) || f.size > 2 * 1024 * 1024) { omitidos.push(nombre); continue }
      if (total >= MAX_TOTAL) { omitidos.push(nombre); continue }
      try {
        const texto = (await f.text()).slice(0, Math.min(MAX_POR_ARCHIVO, MAX_TOTAL - total))
        total += texto.length
        out.push({ name: nombre, text: texto })
      } catch { omitidos.push(nombre) }
    }
    if (omitidos.length) {
      out.push({ name: t('chat.files_skipped_name'),
                 text: t('chat.files_skipped') + '\n' + omitidos.slice(0, 60).join('\n') })
    }
    setFiles(prev => [...prev, ...out])
  }


  // Cargar modelos disponibles en Ollama para el selector manual.
  // Se refresca cada 20s para que un modelo recién descargado aparezca solo,
  // sin reiniciar Andromeda (plug & play).
  const loadModels = async () => {
    const list = await fetchChatModels()
    if (!list) return
    setOllamaModels(list)
    const names = list.map(m => m?.name ?? m)
    const fm = untrack(forceModel)
    if (fm && names.length && !names.includes(fm)) setForceModel('')   // el forzado ya no existe
  }
  createEffect(() => {
    loadModels()
    const id = setInterval(() => { if (!document.hidden) loadModels() }, 20000)   // en segundo plano no se sondea
    onCleanup(() => clearInterval(id))
  })

  // ── Desplazamiento ────────────────────────────────────────────────────
  // Antes, con CADA token se forzaba un desplazamiento suave hasta el final:
  // mientras escribía era imposible subir a leer. Ahora solo sigue el texto si
  // el usuario está abajo; si sube, se queda donde está y aparece un botón para
  // volver al final.
  let scroller = null
  let pegado = true
  let ultimoLen = 0
  const [verBajar, setVerBajar] = createSignal(false)
  // Ventana de mensajes: en chats largos solo se pintan los últimos (services/msgwindow.js); «mostrar más» amplía y Ctrl/Cmd+F lo muestra todo.
  const [showAll, setShowAll] = createSignal(false)
  const [hiddenBefore, setHiddenBefore] = createSignal(0)
  const [winVer, setWinVer] = createSignal(0)
  let anchor = null                                        // id del primer mensaje visible (no reactivo: lo mueve la memo y «mostrar más»)
  const visibleMsgs = createMemo(() => {
    const all = chatState.messages
    winVer()
    if (showAll()) { setHiddenBefore(0); return all }
    const { start, firstId } = windowStart(all, anchor)
    anchor = firstId
    setHiddenBefore(start)
    return start > 0 ? all.slice(start) : all
  })
  createEffect(() => { activeConvId(); anchor = null; setShowAll(false) })   // otro chat: ventana nueva
  const mostrarAnteriores = () => {
    const all = chatState.messages
    const prevH = scroller?.scrollHeight || 0, prevTop = scroller?.scrollTop || 0
    anchor = expandAnchor(all, hiddenBefore())
    setShowAll(anchor === null)
    setWinVer(v => v + 1)                                 // reevalúa la memo con la nueva ancla
    if (scroller) scroller.scrollTop = prevTop + (scroller.scrollHeight - prevH)   // conserva lo que se estaba leyendo
  }
  onMount(() => {
    const todo = (e) => { if ((e.ctrlKey || e.metaKey) && (e.key === 'f' || e.key === 'F') && hiddenBefore() > 0) setShowAll(true) }
    document.addEventListener('keydown', todo, true)
    onCleanup(() => document.removeEventListener('keydown', todo, true))
  })
  const buscarScroller = (el) => {
    while (el && el !== document.body) {
      const oy = getComputedStyle(el).overflowY
      if ((oy === 'auto' || oy === 'scroll') && el.scrollHeight > el.clientHeight) return el
      el = el.parentElement
    }
    return null
  }
  const alScroll = () => {
    if (!scroller) return
    pegado = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80
    setVerBajar(!pegado)
  }
  let followFrame = null
  const bajar = (suave = true) => {
    if (!scroller) scroller = buscarScroller(endRef)
    if (scroller) scroller.scrollTo({ top: scroller.scrollHeight, behavior: suave && !document.body.classList.contains('no-anim') ? 'smooth' : 'auto' })
    pegado = true; setVerBajar(false)
  }
  createEffect(() => {
    const n = chatState.messages.length
    streamContent()
    if (!scroller) {
      scroller = buscarScroller(endRef)
      scroller?.addEventListener('scroll', alScroll, { passive: true })
    }
    // Un mensaje nuevo del usuario siempre lleva abajo.
    if (n !== ultimoLen) { ultimoLen = n; pegado = true }
    if (pegado && followFrame == null) followFrame = requestAnimationFrame(() => {
      followFrame = null
      if (pegado && scroller) scroller.scrollTop = scroller.scrollHeight
    })
  })
  onCleanup(() => { if (followFrame != null) cancelAnimationFrame(followFrame); scroller?.removeEventListener('scroll', alScroll) })

  // UI7-ATT: cuando Andromeda pide un permiso o hace una pregunta, la tarjeta se trae a la vista con un desplazamiento suave y un realce
  // (antes había que bajar del todo para encontrarla). Si luego queda fuera de la vista, una píldora flotante avisa y lleva hasta ella.
  const [atencion, setAtencion] = createSignal(null)
  const ATT_SEL = '.ag-approve[data-state="pending"], [data-attention="pending"]'
  const fueraDeVista = (el) => {
    if (!scroller) return false
    const r = el.getBoundingClientRect(), c = scroller.getBoundingClientRect()
    return r.bottom < c.top + 40 || r.top > c.bottom - 40
  }
  const cortada = (el) => { scroller ||= buscarScroller(endRef); return !!scroller && el.isConnected && el.getBoundingClientRect().bottom > scroller.getBoundingClientRect().bottom }
  const llevarA = (el) => {
    if (!scroller) scroller = buscarScroller(endRef)
    if (!scroller || !el?.isConnected) return
    const quieto = document.body.classList.contains('no-anim') || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    const r = el.getBoundingClientRect(), c = scroller.getBoundingClientRect()
    const top = scroller.scrollTop + (r.top - c.top) - Math.max(24, (c.height - Math.min(r.height, c.height)) / 2)
    scroller.scrollTo({ top: Math.max(0, top), behavior: quieto ? 'auto' : 'smooth' })
    el.classList.remove('att-pulse'); void el.offsetWidth; el.classList.add('att-pulse')
    setTimeout(() => el.classList.remove('att-pulse'), 1900)
  }
  // Se engancha cuando aparece el final del chat: en una sesión nueva aún no existe al montar y los permisos no se traían a la vista.
  let dejarDeVigilar = null
  onCleanup(() => dejarDeVigilar?.())
  const vigilar = (root) => {
    dejarDeVigilar?.(); dejarDeVigilar = null
    if (!scroller?.isConnected) scroller = null
    if (!root || typeof MutationObserver !== 'function') return
    const vistos = new WeakSet()
    let pend = false
    const revisar = () => {
      pend = false
      if (!scroller) scroller = buscarScroller(endRef)
      let primera = null
      for (const el of root.querySelectorAll(ATT_SEL)) {
        if (!vistos.has(el)) { vistos.add(el); requestAnimationFrame(() => llevarA(el)); setTimeout(() => { if (cortada(el)) llevarA(el) }, 420) }   // la actividad de encima aún puede estar desplegándose
        else if (!primera && fueraDeVista(el)) primera = el
      }
      setAtencion(primera)
    }
    const pedir = () => { if (!pend) { pend = true; requestAnimationFrame(revisar) } }
    const mo = new MutationObserver(pedir)
    mo.observe(root, { childList: true, subtree: true, attributes: true, attributeFilter: ['data-state', 'data-attention'] })
    const onSc = () => { if (atencion()) pedir() }
    root.addEventListener('scroll', onSc, { passive: true, capture: true })
    dejarDeVigilar = () => { mo.disconnect(); root.removeEventListener('scroll', onSc, { capture: true }) }
    pedir()
  }

  // Prompt elegido en Configuración → Biblioteca: se escribe en el campo.
  createEffect(() => {
    const p = pendingPrompt()
    if (!p || !inputRef) return
    // UI-B: «@ruta» (archivo enviado desde el panel Archivos) se AÑADE a lo escrito; el resto de prompts lo sustituye
    // 1.2: {add} (pregunta sobre un dato de un gráfico) también se añade
    const texto = p.add ?? p
    inputRef.value = (p.add || texto.startsWith('@')) && inputRef.value.trim() ? `${inputRef.value.replace(/\s*$/, ' ')}${texto}` : texto
    inputRef.style.height = 'auto'
    inputRef.style.height = Math.min(inputRef.scrollHeight, 160) + 'px'
    inputRef.focus()
    setCanImprove(!!inputRef.value.trim())
    setPendingPrompt(null)
  })

  createEffect(() => {
    const p = sendRequest()
    if (!p) return
    setSendRequest(null)
    if (p.projectPrompt) { setChatCfg(p.config); setForceModel(p.model) }
    untrack(() => send(p.projectPrompt || p))
  })

  // CODE-04: plan aprobado en la tarjeta → sale de modo plan y se ejecuta ESE plan (con su huella)
  let approvedPlan = null
  createEffect(() => {
    const p = planRun()
    if (!p) return
    setPlanRun(null)
    approvedPlan = p
    setCodeCfg({ permission: 'ask' })
    untrack(() => send(t('plan.run_msg')))
  })

  const currentJob=()=>activeConvId() && (agentRun().jobId||agentRun().pendingKey)
  const liveJob=()=>chatState.isStreaming && currentJob() && ['starting','running','waiting_approval'].includes(agentRun().status)
  const pendingNotes=()=>notes().filter(n=>n.conv===activeConvId())
  // UI7-ACC: acceso a carpetas locales desde el chat. `accessReq` = tarjeta «Dar acceso»; `convFolder` = carpeta conectada a la conversación.
  const [accessReq, setAccessReq] = createSignal(null)
  const [folderVer, setFolderVer] = createSignal(0)
  const convFolder = () => { folderVer(); return props.codeView ? null : attachedFor(activeConvId() || 'nueva') }
  let folderForNext = null, skipAccessOnce = false
  async function concederAcceso(path, prompt) {
    setAccessReq(r => r && { ...r, busy: true, error: '' })
    const g = await grantFolder(path, (u, b) => axios.post(u, b, { timeout: 15000 }).then(r => r.data))
    if (!g.ok) { setAccessReq(r => r && { ...r, busy: false, error: g.error }); return }
    setAccessReq(null)
    folderForNext = g.folder
    if (prompt) send(prompt); else { attach(activeConvId() || 'nueva', g.folder, { incognito: props.incognito?.() || false }); setFolderVer(v => v + 1) }
  }
  function seguirSinAcceso(prompt) { setAccessReq(null); skipAccessOnce = true; send(prompt) }
  async function conectarCarpeta() {
    const r = await pickFolder(window, (u) => axios.post(u, {}, { timeout: 120000 }).then(x => x.data))
    if (r.path) concederAcceso(r.path, null)
  }
  function desconectarCarpeta() { detach(activeConvId() || 'nueva'); setFolderVer(v => v + 1) }

  async function send(promptOverride) {
    if (typeof promptOverride !== 'string') { if (rewriting()) return; cancelImprovement() }
    const prompt = (typeof promptOverride === 'string' ? promptOverride : inputRef?.value || '').trim()
    if (!prompt || (folderBusy()?.prompt === prompt && folderBusy().conv === activeConvId())) return
    if (!props.codeView && typeof promptOverride !== 'string' && restoreIntent(prompt)) {
      const owner=activeConvId()
      const { review }=await import('./RestoreReview.jsx')
      if (!props.incognito?.() && owner===activeConvId() && inputRef?.value.trim()===prompt) {
        histSet('')
        await review(owner)
      }
      return
    }
    setFolderBusy(null)
    const own = props.codeView && typeof promptOverride !== 'string' ? codeSlashOf(prompt, projectCmds()) : null
    if (own) { runCodeSlash(own); return }          // /plan, /btw, /compact, /diff… y los de .andromeda/commands
    const act = typeof promptOverride === 'string' ? null : actionOf(prompt, allCmds())
    const cc = typeof promptOverride === 'string' ? null : ccSlashOf(prompt)
    if (cc) { runCcSlash(cc); return }              // /goal, /code-review, /simplify, /security-review, /run, /verify: los resuelve la interfaz con el servidor
    if (act) { runSlashAction(act); return }        // /clear, /help, /skills, /plan: los ejecuta la interfaz, nunca llegan al modelo
    if (typeof promptOverride !== 'string') { if (!props.incognito?.()) saveHistory(histList = pushHistory(histList, prompt)); histNav = startNav(); histFound = -1; clearDraft(activeConvId() || 'nueva') }   // CC-27
    setSlashNote('')
    if (chatState.isStreaming) {            // responde aún: se pone en cola en vez de perder lo escrito
      if(liveJob() && prompt.length<=8000){
        submitNote(currentJob(),activeConvId(),prompt)
        if(inputRef){inputRef.value='';inputRef.style.height='auto';setCanImprove(false)}
        return
      }
      const r = enqueue(queue(), prompt)
      if (r.added) { setQueue(r.queue); if (inputRef) { setCanImprove(false); setImproveUndo(null); inputRef.value = ''; inputRef.style.height = 'auto' } }
      return
    }
    if (inputRef) { setCanImprove(false); setImproveUndo(null); inputRef.value = ''; inputRef.style.height = 'auto' }

    // UI7-ACC: el mensaje nombra una carpeta o archivo del equipo fuera de lo que Andromeda puede leer → antes de enviarlo se ofrece
    // «Dar acceso» (en vez de que el modelo conteste «no tengo permiso» sin salida).
    if (!props.codeView && !folderForNext && !skipAccessOnce) {
      const conectada = convFolder()
      const rutas = detectLocalPaths(prompt).filter(r => !covered(r, conectada ? [conectada] : []))
      if (rutas.length) { setAccessReq({ path: rutas[0], prompt, busy: false, error: '' }); return }
    }
    skipAccessOnce = false
    const folderConv = folderForNext || convFolder()
    folderForNext = null

    // Adjuntar contenido de archivos como contexto antes del prompt del usuario
    const att = files()
    let fullPrompt = prompt
    if (att.length) {
      const blocks = att.map(f => `--- ${f.name} ---\n${f.text}`).join('\n\n')
      fullPrompt = `${t('chat.files_context')}\n\n${blocks}\n\n---\n\n${prompt}`
    }

    // Reservar el turno y su contexto antes de cualquier await (miniaturas, plugins).
    const pictures = images().slice(0, 3)
    const privateChat = props.incognito?.() || false
    const wantsImage = imageMode()
    let useAgent = !!props.codeView || agentOn() || !!folderConv          // UI7-ACC: con carpeta conectada responde el agente, que sí puede leerla
    const armed = takeBoost(activeConvId())
    const selectedModel = armed?.model || forceModel()
    const requestContext = { app_mode: appMode(), ...memoryModeField() }
    const selectedBoost = armed?.level || boostLevel(selectedModel)
    const selectedAgent = selectedModel || ollamaModels()[0]
    const agentContext = { ...requestContext, power: selectedBoost || boostLevel(selectedAgent) || undefined, model_auto: !selectedModel || undefined }
    const cfg = { ...chatCfg() }
    const code = props.codeView ? { ...codeCfg() } : null
    const instructions = customInstructions()
    const ap = approvedPlan
    addUserMessage(prompt, (pictures.length || att.length) ? {
      images: [], files: att.map(f => ({ name: f.name, size: (f.text || '').length })),
    } : null)
    const reqId = crypto.randomUUID()
    startAssistantMessage(reqId, privateChat)
    const sendConv = activeConvId()
    if (folderConv && !props.codeView) { attach(sendConv || 'nueva', folderConv, { incognito: privateChat }); setFolderVer(v => v + 1) }
    const project = activeProject()
    const style = styleFields(activeConv(), responseStyle(), styleCustom(), approvedPluginStyleIds())
    const histSnap = chatState.messages.slice()
    setImages([]); setShowImages(false); setFiles([])
    if (pictures.length) {
      const thumbs = await Promise.all(pictures.map(img => miniatura(img)))
      if (!isRequestLive(reqId)) return
      thumbs.forEach((m, i) => imagenesCompletas.set(m, pictures[i]))
      attachThumbnails(reqId, thumbs)
    }
    if (!useAgent && !privateChat && !wantsImage && !/^\/(imagen|image)\s+/i.test(prompt)) {
      try {
        const { data } = await axios.post('/api/chat/intent', { prompt }, { timeout: 3000 })
        useAgent = data.kind === 'create_file'
      } catch { /* el chat sigue disponible si falla la clasificación */ }
      if (!isRequestLive(reqId)) return
    }
    if (useAgent) approvedPlan = null
    let preflightDone = false
    if (!props.codeView && !wantsImage && !/^\/(imagen|image)\s+/i.test(prompt)) {   // (en Code no se para la tarea: la propuesta llega al terminar) 16-dic: plugins/conectores que harían falta se preguntan ANTES de empezar
      const { preflightSuggest } = await import('../services/preflight.js')
      const pf = await preflightSuggest({ text: prompt, conv: sendConv || 'chat', incognito: privateChat,
        post: (u, b) => axios.post(u, b, { timeout: 15000 }).then(r => r.data), show: card => { if (isRequestLive(reqId) && activeConvId() === sendConv) setInstallSuggestion({ ...card, reqId }); else card.onDone('later') } })
      if (!isRequestLive(reqId)) return
      preflightDone = pf.asked
      if (pf.choice === 'timeout' && installSuggestion()?.reqId === reqId) setInstallSuggestion(null)
    }
    const imgPrompt = wantsImage ? prompt : (/^\/(imagen|image)\s+/i.test(prompt) ? prompt.replace(/^\/(imagen|image)\s+/i, '') : null)
    if (imgPrompt) { generateImageMessage(reqId, imgPrompt, sendConv, privateChat); return }
    if (props.codeView && !code.folderId) { failMessage(reqId, `${t('code.pick_first')}`); return }

    if (useAgent) {                                     // ── Modo agente: /api/agent/jobs con pasos y aprobaciones
      const model = selectedAgent || (await loadModels(), ollamaModels()[0])   // recién abierta: espera la lista
      if (!selectedAgent) { if (!isRequestLive(reqId)) return; agentContext.power = selectedBoost || boostLevel(model) || undefined }
      if (!model) { failMessage(reqId, `${t('ag.no_model')}`); return }
      const hist = props.codeView ? codeHistory(histSnap, prompt, privateChat ? null : compactOf(sendConv)) : histSnap
        .filter(m => !m.streaming && !m.error && m.content && m.role)
        .filter((m, i, arr) => !(i === arr.length - 1 && m.role === 'user' && m.content === prompt))
        .slice(-8).map(m => ({ role: m.role, content: (m.content || '').slice(0, 2000) }))
      const planMode = props.codeView && code.permission === 'plan'
      setCancelFor(sendConv, () => cancelAgent(sendConv || 'agent'))
      runAgent({ messages: [...hist, { role: 'user', content: fullPrompt }], model, requestContext: agentContext,
                 convId: sendConv || 'agent', install_preflight: preflightDone || undefined, incognito: privateChat,
                 responseStyle: style.response_style, styleCustom: style.style_custom,
                 extra: props.codeView ? { ...codeJobOptions({ ...code, on: true }), session_work: sessionWork(histSnap), ...(ap ? { plan: ap.plan, plan_fp: ap.fp, mode: 'act' } : {}), ...(instructions.trim() ? { user_instructions: instructions } : {}) } : (() => {
                   const pr = project          // chat de un proyecto: sus instrucciones, su memoria y su carpeta llegan al agente
                   return { ...folderJobOptions(folderConv), ...(pr && !folderConv ? { project_id: pr.id, project_name: pr.name, project_instructions: pr.instructions || '', project_memory: pr.memory || '' } : {}),
                            ...(instructions.trim() ? { user_instructions: instructions } : {}) }
                 })(),
                 onRefresh: () => refreshSession(privateChat) })
        .then((res) => settleAgent(res, { reqId, sendConv, prompt, planMode }))
      return
    }
    clearFinishedAgent(sendConv)
    const cancel = openStream({
      prompt: fullPrompt, strategy: 'auto', requestContext,
      images: pictures,
      incognito: privateChat,
      parallel_policy: cfg.parallel_policy,
      max_parallel: cfg.max_parallel,
      specialist_levels: cfg.specialist_levels,
      force_model: selectedModel || null,
      ...(selectedModel && selectedBoost ? { power_level: selectedBoost } : {}),
      ...style,
      ...(instructions.trim() ? { user_instructions: instructions } : {}),
      // Proyecto de la conversación: instrucciones + memoria del proyecto y su
      // carpeta de archivos. Antes nunca se enviaba y los proyectos no hacían nada.
      ...(() => {
        const pr = project
        if (!pr) return {}
        const instr = [pr.instructions, pr.memory].filter(x => (x || '').trim()).join('\n\n')
        return { project_id: pr.id, project_name: pr.name, project_instructions: instr }
      })(),
      // El mensaje actual ya se añadió al chat (addUserMessage) y va aparte
      // como `prompt`: si se incluye aquí, el modelo lo recibe dos veces.
      conversation_id: sendConv || undefined,
      conversation_history: histSnap
        // Sin mensajes de error: entraban como respuestas del asistente y el
        // modelo acababa hablando de "un problema con la respuesta anterior".
        .filter(m => !m.streaming && !m.error && m.content && m.role)
        .filter((m, i, arr) => !(i === arr.length - 1 && m.role === 'user' && m.content === prompt))
        .slice(-8)
        .map(m => ({ role: m.role, content: (m.content || '').slice(0, 500) })),
      onToken: (token, specId, stage, info) => appendToken(token, specId, stage, reqId, info),
      onThinking: (piece) => appendThinking(piece, reqId),
      onPlaceholder: (phrase, level, phase) => showPlaceholder(phrase, level, reqId, phase),
      onActivity: (st) => { if (isRequestLive(reqId)) setActivity(sendConv, st) },
      onComplete(meta) {
        if (!isRequestLive(reqId)) return
        setActivity(sendConv, null)
        if (privateChat) meta = { ...meta, trace_id: null }
        finalizeMessage(reqId, meta)
        setCancelFor(sendConv, null)
        // Notificar que la respuesta terminó (según preferencias de alertas)
        try {
          import('./AlertsWidget.jsx').then(m => m.notifyComplete?.(meta?.latency_ms || 0))
        } catch { /* carga de fondo: un fallo puntual no debe molestar al usuario */ }
      },
      onError(err) {
        if (!isRequestLive(reqId)) return
        setActivity(sendConv, null)
        failMessage(reqId, `${err?.message || t('js.conn_error')}`)
        setCancelFor(sendConv, null)
      },
    })
    setCancelFor(sendConv, cancel)
  }

  const stepsMeta = (steps) => (steps || []).map(s => ({ n: s.n, name: s.name, kind: s.kind, ok: s.ok, ms: s.ms, ...(s.agent ? { agent: s.agent } : {}), step_id: s.step_id, group_key: s.group_key, args: s.args, result: (s.result || '').slice(0, s.name === 'run_command' ? 4100 : 400),
    ...(s.say ? { say: s.say } : {}), ...(s.exec ? { exec: s.exec } : {}), ...(s.images ? { images: s.images } : {}) }))

  const outputsMeta = (res) => (res.outputs?.length ? { agent_outputs: res.outputs } : {})
  /** Cierra la respuesta de una tarea del agente: error, carpeta ocupada o texto con sus pasos. */
  function settleAgent(res, { reqId, sendConv, prompt, planMode }) {
    if (!isRequestLive(reqId)) return
    if (res.status === 'error') { failMessage(reqId, `${res.error || t('js.conn_error')}`, outputsMeta(res)) }
    else if (res.status === 'folder_busy') {                       // ACC-03: no se pierde el mensaje: esperar o worktree nuevo
      setFolderBusy({ busy: parseBusy(409, res.busy), prompt, conv: activeConvId() })
      failMessage(reqId, t('err.folder_busy'))
    }
    else {
      appendToken(res.text || (res.status === 'cancelled' ? t('ag.cancelled') : t('ag.no_text')), null, null, reqId)
      finalizeMessage(reqId, { agent_steps: stepsMeta(res.steps),
                               agent_elapsed: res.elapsed, agent_status: res.status, cancelled: res.status === 'cancelled', ...(res.checkpoint ? { agent_cp: res.checkpoint } : {}),
                               ...((() => { const pr = planMode && proposalOf({ permission: 'plan', status: res.status, text: res.text }); return pr ? { plan_card: { text: pr.text } } : {} })()),
                               ...(res.skill ? { skill_used: { id: res.skill.id, reason: res.skill.reason, terms: res.skill.terms || [], tokens: res.skill.tokens || 0 } } : {}),
                               ...(res.stop?.resume ? { agent_resume: { prompt: res.stop.resume.prompt, done: res.stop.resume.done, total: res.stop.resume.total, reason: res.stop.reason } } : {}),
                               ...(res.claims?.length ? { agent_claims: res.claims.slice(0, 5) } : {}),
                               ...outputsMeta(res),
                               ...(res.subagents?.length ? { agent_subagents: res.subagents.slice(0, 5) } : {}),
                               ...(res.team?.length ? { agent_team: teamMeta(res.team) } : {}),
                               ...(res.context ? { agent_context: res.context } : {}),
                               ...(res.intent ? { agent_intent: res.intent } : {}) })
    }
    setCancelFor(sendConv, null)
  }

  // Al recargar la ventana, una tarea en marcha seguía viva en el servidor (y con la carpeta reservada), pero el chat se quedaba mudo:
  // ni se veía el permiso que esperaba. Ahora la conversación abierta la vuelve a seguir desde el principio.
  createEffect(() => {
    const conv = activeConvId()
    if (!conv) return
    untrack(async () => {
      const last = chatState.messages.at(-1)
      if (chatState.isStreaming || !last || props.incognito?.()) return
      const job = await orphanJob(conv, last.role === 'user' ? Date.parse(last.timestamp) || 0 : 0)
      if (!job || activeConvId() !== conv || chatState.isStreaming) return
      const reqId = crypto.randomUUID()
      startAssistantMessage(reqId, false)
      setCancelFor(conv, () => cancelAgent(conv))
      settleAgent(await runAgent({ attach: job.id, convId: conv, onRefresh: () => refreshSession(false) }), { reqId, sendConv: conv, prompt: last.content, planMode: false })
    })
  })

  // ── Imágenes (local, vía Ollama) ───────────────────────────────────────────
  async function generateImageMessage(reqId, prompt, sendConv, privateChat) {
    const ctl = new AbortController()
    const abortImage = () => ctl.abort()
    setCancelFor(sendConv, abortImage)
    try {
      const r = await axios.post('/api/images/generate', { prompt, incognito: privateChat }, { signal: ctl.signal, timeout: 620000 })
      appendToken(`![${prompt.replace(/[\[\]\n]/g, ' ').slice(0, 120)}](${r.data.url})\n\n*${r.data.model} · ${r.data.width}×${r.data.height} · ${r.data.seconds} s*`, null, null, reqId)
      finalizeMessage(reqId, { image_model: r.data.model, image_seconds: r.data.seconds })
    } catch (e) {
      if (axios.isCancel?.(e) || e?.code === 'ERR_CANCELED') failMessage(reqId, `${t('img.cancelled')}`)
      else failMessage(reqId, `${e?.response?.data?.detail || t('img.error')}`)
    }
    if (cancelMap()[convKey(sendConv)] === abortImage) setCancelFor(sendConv, null)
    if (activeConvId() === sendConv && !chatState.isStreaming) setImageMode(false)
  }

  // Sugerencias de seguimiento: tras terminar una respuesta (si el ajuste está activo) se piden 3 preguntas cortas al modelo local.
  const [sugs, setSugs] = createSignal({ id: null, items: [] })
  let sugSeq = 0, sugFor = null
  // Al activar el ajuste no se piden sugerencias retroactivas para una respuesta que ya estaba ahí.
  createEffect(() => { if (followUps()) { const m = untrack(() => chatState.messages); sugFor = m[m.length - 1]?.id ?? null } })
  createEffect(() => {
    const streaming = chatState.isStreaming
    const msgs = chatState.messages
    const last = msgs[msgs.length - 1]
    if (streaming || !last || last.role !== 'assistant' || !last.content || last.error || !followUps()) { setSugs({ id: null, items: [] }); return }
    if (sugFor === last.id) return            // ya pedidas (o en camino) para este mensaje
    sugFor = last.id
    const mine = ++sugSeq, prev = msgs[msgs.length - 2]
    axios.post('/api/suggest', { user: prev?.role === 'user' ? prev.content : '', assistant: last.content, model: untrack(forceModel) || undefined }, { timeout: 70000 })
      .then(r => { if (mine === sugSeq) setSugs({ id: last.id, items: r.data?.suggestions || [] }) })
      .catch(() => { if (mine === sugSeq) setSugs({ id: last.id, items: [] }) })
  })
  const usarSugerencia = (txt) => { setSugs({ id: null, items: [] }); send(txt) }

  // No solicitar instalaciones al volver a abrir un mensaje ya terminado.
  const useSkillCmd = (txt) => { if (inputRef) { inputRef.value = txt + (inputRef.value || ''); inputRef.focus() } }

  // ── Voz: dictado local + lectura en voz alta ───────────────────────────────
  // «Mejorar prompt»: el modelo local reescribe lo escrito y el texto nuevo sustituye al original en el propio cuadro.
  // Se puede deshacer y nunca se envía solo.
  let improvement
  const [improving, setImproving] = createSignal(false)      // el modelo está escribiendo la versión nueva
  const [rewriting, setRewriting] = createSignal(false)      // el texto se está cambiando a la vista
  function cancelImprovement() {
    improvement?.abort()
    improvement = undefined
    setImproving(false)
  }
  onCleanup(cancelImprovement)
  const [improveUndo, setImproveUndo] = createSignal(null)
  const growInput = () => { if (inputRef) { inputRef.style.height = 'auto'; inputRef.style.height = Math.min(inputRef.scrollHeight, 160) + 'px' } }
  const [canImprove,setCanImprove]=createSignal(false)
  createEffect(()=>{ activeConvId(); cancelImprovement(); setImproveUndo(null); setCanImprove(!!inputRef?.value.trim()) })
  async function improvePrompt() {
    const owner=activeConvId(),source=inputRef?.value
    const text = (source || '').trim()
    if (!text || improving() || rewriting() || chatState.isStreaming) return
    const request = improvement = new AbortController()
    const current = () => owner === activeConvId() && source === inputRef?.value
    setImproving(true); setVoiceErr(''); setImproveUndo(null)
    inputRef.focus()                                       // Escape cancela desde el cuadro
    try {
      const r = await axios.post('/api/improve', { prompt: text, model: forceModel() || undefined }, { timeout: 200000, signal: request.signal })
      if (request.signal.aborted || !current()) return
      if (!r.data?.improved) { setVoiceErr(t('improve.none')); return }
      improvement = undefined
      setImproving(false); setRewriting(true)
      const changed = await rewriteText(inputRef, composerEl, () => {
        if (!current()) return false
        histSet(r.data.improved); growInput()
        return true
      })
      if (changed) { setImproveUndo(source); inputRef?.focus() }
    } catch (e) { if (!request.signal.aborted && current()) setVoiceErr(errorMessage(e)) }
    finally { setRewriting(false); if (improvement === request) { improvement = undefined; setImproving(false) } }
  }
  const undoImprove = () => { if (inputRef && improveUndo() != null) { histSet(improveUndo()); growInput(); inputRef.focus() } setImproveUndo(null) }

  // 1.2: «pausa», «barras», «elige Norte»… mandan sobre el gráfico que la persona tiene activo; el resto es un mensaje normal.
  async function vizVoice(text) {
    const viz = (await import('../stores/viz.js')).activeViz()
    if (!viz) return false
    const cmd = (await import('../services/vizops.js')).vizCommand(text, viz.labels())
    return !!cmd && viz.run(cmd)
  }
  async function toggleMic() {
    setVoiceErr(''); setVoiceNeedsModel(false)
    if (rec()) {
      const r = rec(); setRec(null); setVoiceBusy(true); playSound('record_stop')
      try {
        const blob = await r.stop()
        const text = await transcribe(blob, lang())
        if (!text) { setVoiceErr(t('voice.nothing')); return }
        const run = agentRun()
        if (voiceMode() && run.jobId && run.status === 'running') {            // NEW-21: con tarea en marcha se decide la intención
          const { postVoiceIntent } = await import('../services/voiceIntent.js')     // 13-dic (rendimiento): se carga al usarse
          const a = await postVoiceIntent(text, run.jobId, (u, b) => axios.post(u, b).then(r => r.data).catch(e => ({ action: 'error', error_key: e?.response?.data?.error_key })))
          if (a.stopSpeech) stopSpeaking()
          if (a.send) send(a.send)
          else if (a.aside && inputRef) { inputRef.value = a.aside; inputRef.focus() }
          else if (a.input && inputRef) { inputRef.value = a.input; inputRef.focus() }
          if (a.notice) setVoiceErr(t(a.notice).replace('{status}', t('tasks.st_' + (a.args?.status || ''))).replace('{n}', a.args?.n ?? ''))
        }
        else if (voiceMode()) { if (!(await vizVoice(text))) send(text) }
        else if (inputRef) {
          inputRef.value = (inputRef.value ? inputRef.value + ' ' : '') + text
          inputRef.style.height = 'auto'; inputRef.style.height = Math.min(inputRef.scrollHeight, 160) + 'px'
          inputRef.focus()
        }
      } catch (e) {
        setVoiceErr(e?.response?.data?.detail || t('voice.error'))
      } finally { setVoiceBusy(false) }
      return
    }
    stopSpeaking()
    // Sin motor o sin modelo no se graba nada: se lleva al usuario a Configuración → Voz (donde se instala con su consentimiento)
    const st = await voiceStatus()
    if (!st?.stt?.available) { setVoiceNeedsModel(true); return }
    try { setRec(await startRecording()); playSound('record_start') }
    catch (e) { setVoiceErr(e?.name === 'NotAllowedError' ? t('voice.denied') : t('voice.error')) }
  }
  onCleanup(() => { rec()?.cancel?.(); stopSpeaking() })

  // En modo voz, la respuesta terminada se lee en voz alta (no errores, no cancelaciones, no imágenes).
  let wasStreamingV = false
  createEffect(() => {
    const s = chatState.isStreaming
    if (wasStreamingV && !s) untrack(() => {
      const last = chatState.messages.at(-1)
      if (voiceMode() && last?.role === 'assistant' && !last.error && !last.metadata?.cancelled && !last.metadata?.image_model && last.content) import('../services/neuralVoice.js').then((m) => m.speakAuto(last.content, lang(), { engine: ttsEngine(), voice: ttsVoice(), rate: ttsRate() }))   // 13-dic: carga al usarse
    })
    wasStreamingV = s
  })

  // Cola: al terminar una respuesta (o fallar) sale el siguiente mensaje. Parar con ✕ vacía la cola: es una orden explícita.
  let wasStreaming = false
  createEffect(() => {
    const s = chatState.isStreaming
    if (wasStreaming && !s) untrack(() => {
      if (folderBusy()?.conv === activeConvId() && folderBusy()) return
      if (sendNowText) { const x = sendNowText; sendNowText = null; send(x); return }
      if (!queue().length || !canSend()) return
      const { next, queue: rest } = dequeue(queue())
      setQueue(rest)
      if (next) send(next)
    })
    wasStreaming = s
  })

  // Acciones del último mensaje: regenerar (repite la pregunta) y editar y reenviar (la devuelve al cuadro).
  onCleanup(on('chat:regenerate', () => { const q = popLastTurn(); if (q) send(q) }))
  // Editar un mensaje cualquiera: lo posterior queda como otra versión (‹ 1/2 ›) y se reenvía el texto nuevo.
  onCleanup(on('chat:edit-at', ({ id, text }) => {
    const i = chatState.messages.findIndex(m => m.id === id)
    const nuevo = (text || '').trim()
    if (i < 0 || !nuevo || !beginEdit(i)) return
    send(nuevo)
  }))
  // Editar solo una selección: va como un mensaje normal con el fragmento y la orden (el mensaje original no se toca).
  onCleanup(on('chat:edit-selection', ({ prompt }) => {
    if (typeof prompt !== 'string' || !prompt.trim() || !canSend()) return
    send(prompt)
  }))
  onCleanup(on('chat:edit-last', () => {
    const q = popLastTurn()
    if (!q || !inputRef) return
    inputRef.value = q
    inputRef.style.height = 'auto'; inputRef.style.height = Math.min(inputRef.scrollHeight, 160) + 'px'
    inputRef.focus()
  }))

  function onPaste(e) {
    const text = e.clipboardData?.getData('text') || ''
    if (!shouldAttachPaste(text)) return
    e.preventDefault()
    const room = MAX_TOTAL - files().reduce((n, f) => n + (f.text || '').length, 0)
    const { text: body, cut } = clampPaste(text, MAX_POR_ARCHIVO, room)
    if (!body) return
    setFiles(prev => [...prev, { name: `${t('chat.pasted')} (${text.length.toLocaleString()} ${t('chat.chars')})${cut ? ' ' + t('chat.paste_cut') : ''}.txt`, text: body }])
  }

  function cancel() {
    setQueue([])
    const card = installSuggestion()
    if (card?.preflight && card.conv === activeConvId()) { card.onDone('later'); setInstallSuggestion(null) }
    setActivity(activeConvId(), null)
    const run = liveJob() ? agentRun() : null
    cancelFn()?.()
    setCancelFn(null)
    const last = chatState.messages.at(-1)
    if (!last?.streaming) return
    if (run) appendToken((run.live || '').trim() || t('ag.cancelled'), null, null, last.id)      // antes quedaba un mensaje vacío: se conserva lo escrito y los pasos
    finalizeMessage(last.id, { cancelled: true, ...(run ? { agent_steps: stepsMeta(run.steps), ...(run.team?.length ? { agent_team: teamMeta(run.team) } : {}), agent_status: 'cancelled' } : {}) })
  }

  // ── Slash commands: menú de autocompletado al escribir "/" ────────────
  const [slashOpen, setSlashOpen] = createSignal(false)
  const [slashSel, setSlashSel] = createSignal(0)
  const [generalCmds, setAllCmds] = createSignal([])
  const [projectCmds, setProjectCmds] = createSignal([])
  const allCmds = createMemo(() => (props.codeView ? codeCatalog(generalCmds(), projectCmds(), tp) : generalCmds()))
  const loadProjectCmds = (fid = props.codeView ? codeCfg().folderId : '') => {
    if (fid) axios.get(`/api/code/folders/${encodeURIComponent(fid)}/commands`).then(r => { if (codeCfg().folderId === fid) setProjectCmds(r.data.commands || []) }).catch(() => {})
  }
  createEffect(() => { const fid = props.codeView ? codeCfg().folderId : ''; setProjectCmds([]); loadProjectCmds(fid) })
  // Un conector MCP como 'fetch' o 'brave-search' ya da acceso a internet:
  // seguir avisando de que "la búsqueda está desactivada" sería falso.
  const [webViaMcp, setWebViaMcp] = createSignal(false)
  async function checkWebAccess() {
    try {
      const r = await axios.get('/api/mcp/status')
      const servers = r.data?.servers || {}
      const WEB = ['fetch', 'brave-search', 'web-search', 'playwright', 'puppeteer']
      setWebViaMcp(Object.entries(servers).some(
        ([id, s]) => s?.connected && WEB.some(w => id.includes(w))))
    } catch { setWebViaMcp(false) }
  }
  onMount(async () => {
    try { setAllCmds((await axios.get('/api/commands/catalog')).data.commands || []) }
    catch { try { setAllCmds((await axios.get('/api/commands')).data.commands || []) } catch { /* carga de fondo: un fallo puntual no debe molestar al usuario */ } }
    checkWebAccess()
  })
  // Reaccionar cuando el usuario active un conector en otra pantalla.
  onCleanup(on(SYSTEM_CHANGED, checkWebAccess))
  // Solo se ofrece mientras se escribe el comando (una palabra tras "/").
  const slashMatches = () => matchCommands(allCmds(), inputRef?.value || '')
  // Menciones «@archivo» (solo en Code, con carpeta elegida): se busca por nombre en la carpeta de trabajo; insertar es solo texto.
  const [mentionHits, setMentionHits] = createSignal([])
  const [mentionOpen, setMentionOpen] = createSignal(false)
  const [mentionSel, setMentionSel] = createSignal(0)
  let mentionTimer = null
  function updateMention() {
    clearTimeout(mentionTimer)
    const fid = props.codeView ? codeCfg().folderId : null
    const tok = fid && inputRef ? mentionAt(inputRef.value, inputRef.selectionStart) : null
    if (!tok || !tok.query) { setMentionOpen(false); setMentionHits([]); return }
    mentionTimer = setTimeout(async () => {
      try {
        const r = await axios.get(`/api/code/folders/${encodeURIComponent(fid)}/fs/search`, { params: { q: tok.query } })
        const cur = inputRef ? mentionAt(inputRef.value, inputRef.selectionStart) : null
        if (!cur || cur.query !== tok.query) return                         // el texto cambió mientras tanto
        const hits = (r.data.hits || []).filter(h => h.kind === 'name').slice(0, 8)
        setMentionHits(hits); setMentionSel(0); setMentionOpen(hits.length > 0)
      } catch { setMentionOpen(false) }
    }, 120)
  }
  onCleanup(() => clearTimeout(mentionTimer))
  function applyMentionHit(h) {
    if (!inputRef) return
    const r = applyMention(inputRef.value, inputRef.selectionStart, h.path)
    inputRef.value = r.value
    setMentionOpen(false); setMentionHits([])
    inputRef.focus(); inputRef.setSelectionRange(r.caret, r.caret)
    inputRef.dispatchEvent(new Event('input', { bubbles: true }))
  }
  // Lista única para el lector de pantalla: o comandos o menciones
  const popup = () => (slashOpen() && slashMatches().length ? { kind: 'slash', items: slashMatches(), sel: slashSel() }
    : mentionOpen() && mentionHits().length ? { kind: 'mention', items: mentionHits(), sel: mentionSel() } : null)
  // Respuestas de /help y /skills: se muestran en el propio chat, sin enviarse al modelo
  const [slashNote, setSlashNote] = createSignal('')
  createEffect(() => { activeConvId(); setSlashNote('') })                // la nota es de la conversación donde se pidió
  async function runSlashAction(cmd) {
    if (inputRef) { setCanImprove(false); setImproveUndo(null); inputRef.value = ''; inputRef.style.height = 'auto' }
    setSlashOpen(false)
    if (cmd.name === 'clear') { newConversation(activeProject()?.id || null, props.codeView ? 'code' : 'chat'); setSlashNote(''); return }
    if (cmd.name === 'plan') { toggleSidePanel(); return }
    if (cmd.name === 'help') { setSlashNote(helpText(allCmds(), { skillLabel: t('slash.skill'), aliasLabel: t('slash.alias') })); return }
    if (cmd.name === 'skills') {
      try {
        const l = (await axios.get('/api/skills')).data.skills || []
        setSlashNote(l.length ? l.filter(x => (x.kind || 'skill') === 'skill').map(x => `/${x.id} — ${(x.description || '').slice(0, 120)}`).join('\n') : t('slash.no_skills'))
      } catch { setSlashNote(t('slash.no_skills')) }
    }
  }
  /** Comandos de Andromeda Code (services/codeCommands.js): aquí solo se les da acceso a la red y a la interfaz. */
  async function runCodeSlash(cmd) {
    if (inputRef) { setCanImprove(false); setImproveUndo(null); inputRef.value = ''; inputRef.style.height = 'auto' }
    setSlashOpen(false)
    const conv = activeConvId(), incog = props.incognito?.() || false
    let covers = null
    const note = (s) => { if (activeConvId() === conv) setSlashNote(s) }
    try {
      note(await runCodeCommand(cmd, { tp, note, send, draft: (txt) => { histSet(txt); growInput(); inputRef?.focus() }, openPane: openCodePane,
        get: (u) => axios.get(u, { timeout: 15000 }).then(r => r.data), post: (u, b) => axios.post(u, b, { timeout: 180000 }).then(r => r.data),
        permission: () => codeCfg().permission, setPermission: (m) => setCodeCfg({ permission: m }),
        permissionText: () => `${t(labelKey(codeCfg().permission))}: ${t(descKey(codeCfg().permission))}`,
        jobId: () => (liveJob() ? currentJob() : null), folderId: () => codeCfg().folderId, folderName: () => folders().find(f => f.id === codeCfg().folderId)?.name || '',
        model: () => forceModel() || ollamaModels()[0] || '', conv: () => conv || 'agent', incognito: () => incog,
        history: () => { const c = toCompact(chatState.messages, compactOf(conv)); covers = c.lastId; return c.messages },
        saveCompact: (messages) => saveCompact(conv, { lastId: covers, messages }) }))
    } catch (e) { note(errorMessage(e)) }
  }
  // I1 · CC-13/15/06: comandos con argumentos. Ninguno concede permisos: la meta solo hace seguir al bucle, las revisiones son de solo lectura y
  // las recetas solo dicen QUÉ comando usar (sigue pidiendo aprobación por comando).
  const [goalOpen, setGoalOpen] = createSignal(false)
  async function runCcSlash({ name, args }) {
    if (inputRef) { setCanImprove(false); setImproveUndo(null); inputRef.value = ''; inputRef.style.height = 'auto' }
    setSlashOpen(false)
    if (name === 'goal') {
      if (!args) { setGoalOpen(true); setSlashNote(tp('pmn.sl_goal_need')); return }
      try {
        await axios.put('/api/goal', { conv_id: activeConvId() || 'agent', condition: args, max_turns: 8 })
        setGoalOpen(true); setSlashNote(tp('pmn.sl_goal_set'))
      } catch (e) { setSlashNote(errorMessage(e)) }
      return
    }
    if (name === 'run' || name === 'verify') {
      const folderId = codeCfg().folderId
      if (!folderId) { setSlashNote(tp('pmn.sl_need_folder')); return }
      try {
        const r = await axios.post('/api/cc/recipes/run-plan', { folder_id: folderId, name: args || name })
        if (r.data?.prompt) send(r.data.prompt)
      } catch (e) { setSlashNote(`${tp('pmn.sl_recipe_fail')}: ${e?.response?.data?.detail || errorMessage(e)}`) }
      return
    }
    const model = forceModel() || ollamaModels()[0]
    if (!model) { setSlashNote(tp('pmn.sl_model_need')); return }
    try {
      const r = await axios.post(`/api/review/${name}`, { model }, { validateStatus: () => true })
      const f = r.data?.findings || []
      setSlashNote(f.length ? `${tp('pmn.sl_review_title')}: ${name}\n` + f.slice(0, 20).map(x => `- ${x.severity || ''} ${x.file || ''}${x.line ? ':' + x.line : ''} ${x.title || x.message || ''}`.trim()).join('\n')
        : (r.status < 300 ? tp('pmn.sl_review_none') : tp('pmn.sl_review_fail')))
    } catch { setSlashNote(tp('pmn.sl_review_fail')) }
  }
  // CC-24: al cambiar de modelo a mitad de conversación se avisa de lo que cuesta (la caché KV del anterior no sirve): cifras medidas, nunca inventadas.
  let _prevModel = ''
  createEffect(() => {
    const m = forceModel(); const prev = _prevModel; _prevModel = m
    if (!prev || !m || prev === m || !untrack(() => chatState.messages.length)) return
    untrack(async () => {
      try {
        const est = (await axios.post('/api/cc/model-switch/estimate', estimateBody({ from: prev, to: m, messages: chatState.messages }))).data
        const w = warningParts(est)
        if (w) setSlashNote(tp(w.key).replace('{tokens}', String(w.params.tokens)).replace('{seconds}', String(w.params.seconds ?? '')))
      } catch { /* sin estimación no se avisa */ }
    })
  })
  // MCP-PROMPTS: el prompt de un servidor MCP se pide con sus argumentos y se VUELCA al compositor como borrador editable; no se envía.
  const [mcpForm, setMcpForm] = createSignal(null)          // { cmd, values, ack, busy, error } | null
  async function insertMcpDraft() {
    const f = mcpForm()
    if (!f || !mcpCanSubmit(f.cmd, f.values, f.ack)) return
    setMcpForm({ ...f, busy: true, error: '' })
    try {
      const r = await axios.post('/api/mcp/prompts/get', mcpRequestBody(f.cmd, f.values, f.ack))
      const text = mcpDraftText(r.data)
      if (!text || !inputRef) throw new Error('empty')
      inputRef.value = text
      inputRef.focus()
      inputRef.dispatchEvent(new Event('input', { bubbles: true }))
      setMcpForm(null)
      setSlashNote(t('slash.mcp_done') + (r.data.draft.truncated ? ' ' + t('slash.mcp_cut') : ''))
    } catch { setMcpForm({ ...f, busy: false, error: t('slash.mcp_error') }) }
  }
  function applySlash(cmd) {
    if (!inputRef) return
    if (isMcpPrompt(cmd)) {
      setCanImprove(false); setImproveUndo(null); inputRef.value = ''
      setSlashOpen(false)
      setMcpForm({ cmd, values: mcpInitialValues(cmd), ack: false, busy: false, error: '' })
      if (!(cmd.arguments || []).length && cmd.trusted === true) insertMcpDraft()
      return
    }
    inputRef.value = '/' + cmd.name + ' '
    setSlashOpen(false)
    inputRef.focus()
    inputRef.dispatchEvent(new Event('input', { bubbles: true }))
  }

  function onInput(e) {
    cancelImprovement(); setCanImprove(!!e.currentTarget.value.trim()); setImproveUndo(null)
    e.target.style.height = 'auto'
    e.target.style.height = Math.min(e.target.scrollHeight, 160) + 'px'
    if (e.target.value === '/') loadProjectCmds()                                    // pueden haber cambiado en disco
    const open = slashMatches().length > 0
    setSlashOpen(open)
    if (open) setSlashSel(0)
    updateMention()
    if (!histSetting) { histNav = startNav(); histFound = -1 }                      // escribir a mano sale de la navegación del historial
    saveDraft(activeConvId() || 'nueva', e.target.value, { incognito: props.incognito?.() || false })       // CC-27
  }
  function onKey(e) {
    if (e.key === 'Enter' && e.repeat && !e.shiftKey) { e.preventDefault(); return }
    if (e.key === 'Escape' && improving()) { e.preventDefault(); cancelImprovement(); return }
    if (isImeComposing(e)) return                       // PMN-018: el Enter que confirma una composición IME no envía ni completa
    if (slashOpen()) {
      const list = slashMatches()
      if (e.key === 'ArrowDown') { e.preventDefault(); setSlashSel((slashSel() + 1) % list.length); return }
      if (e.key === 'ArrowUp')   { e.preventDefault(); setSlashSel((slashSel() - 1 + list.length) % list.length); return }
      if (e.key === 'Enter' && !e.shiftKey && list[slashSel()]?.source === 'code' && inputRef?.value.trim() === '/' + list[slashSel()].name) {
        e.preventDefault(); setSlashOpen(false); send(); return            // ya está escrito entero: se ejecuta
      }
      if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
        e.preventDefault(); applySlash(list[slashSel()]); return
      }
      if (e.key === 'Escape')    { setSlashOpen(false); return }
    }
    if (mentionOpen() && mentionHits().length) {
      const l = mentionHits()
      if (e.key === 'ArrowDown') { e.preventDefault(); setMentionSel((mentionSel() + 1) % l.length); return }
      if (e.key === 'ArrowUp')   { e.preventDefault(); setMentionSel((mentionSel() - 1 + l.length) % l.length); return }
      if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) { e.preventDefault(); applyMentionHit(l[mentionSel()]); return }
      if (e.key === 'Escape')    { setMentionOpen(false); return }
    }
    // CC-27: ↑/↓ recorren el historial (cuadro vacío o cursor en el borde); Ctrl+R busca hacia atrás con lo escrito. Solo devuelven TEXTO al cuadro.
    if ((e.key === 'ArrowUp' || e.key === 'ArrowDown') && canNavigate(e, { value: inputRef?.value || '', selStart: inputRef?.selectionStart ?? 0, selEnd: inputRef?.selectionEnd ?? 0, navigating: histNavigating() })) {
      const r = e.key === 'ArrowUp' ? histPrev(histList, histNav, inputRef?.value || '') : histNext(histList, histNav)
      if (r) { e.preventDefault(); histNav = r.state; histSet(r.text); return }
    }
    if ((e.key === 'r' || e.key === 'R') && e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault()
      const i = searchBack(histList, inputRef?.value || '', histFound === -1 ? histList.length : histFound)
      if (i >= 0) { histFound = i; histSet(histList[i]) }
      return
    }
    if (appMode() === 'code' && handleCycleKey(e, codeCfg().permission, (m) => setCodeCfg({ permission: m }))) return   // CODE-03/CC-09: Mayús+Tab cambia el modo (ask → accept_edits → plan; no existe «saltar permisos»)
    if (e.key === 'Escape' && props.codeView && chatState.isStreaming && cancelFn()) { e.preventDefault(); cancel(); return }     // Esc detiene la tarea
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() }
  }

  const sysOk   = () => health()?.status !== 'down'
  const specOk  = () => health()?.specialists?.active > 0
  const canSend = () => sysOk() && specOk() && !chatState.isStreaming

  const placeholder = () => {
    if (liveJob()) return t('u5.clarify')
    if (!sysOk())      return t('chat.ph_system_down')
    if (!specOk())     return t('chat.ph_no_ais')
    if (props.incognito?.()) return t('chat.incognito_active')
    return props.codeView ? t('code2.placeholder') : t('chat.placeholder')
  }

  return (
    <div class="chat-div-height-0">
      <InstallSuggestPopup onUseSkill={useSkillCmd} />
      <Show when={chatState.messages.length}>
        <Suspense fallback={null}><TurnRail hidden={hiddenBefore()} reveal={()=>setShowAll(true)} /></Suspense>
      </Show>
      {/* Mensajes */}
      <div class="chat-scroll18 chat-div-flex-1" >
        <Show
          when={chatState.messages.length > 0 || (props.codeView && !props.incognito?.() && activeConvId() &&
            threadRows().some(th => th.parent === activeConvId() && th.folder_id === codeCfg().folderId))}
          fallback={
            <Show when={!props.codeView} fallback={<CodeStart privateMode={props.incognito?.()} needsModel={sysOk() && !specOk()} onOpenModels={props.onOpenModels} />}>
            <div class="chat-welcome">
              <img class="welcome-logo chat-img-width-2" src="/andromeda-logo.png" alt=""  />
              <h1 class="welcome-title chat-h1-font-size-3" >
                {props.incognito?.() ? t('incognito.title') : 'Andromeda'}
              </h1>
              <div class="welcome-sub chat-div-font-size-4" >
                <Show when={!sysOk()}>
                  <span class="chat-span-color-5">{t("chat.sys_down")}</span>
                </Show>
                <Show when={sysOk() && !specOk()}>
                  <Show when={ollamaModels().length === 0} fallback={
                    <>{t("chat.no_ai_pre")}<span class="chat-span-color-6">{t("chat.ai_models")}</span>{t("chat.no_ai_post")}</>
                  }>
                    {t('chat.no_models_installed')}
                  </Show>
                </Show>
                <Show when={sysOk() && specOk()}>
                  <Show when={isPro()} fallback={t('incognito.subtitle')}>
                    {t('chat.pro_subtitle')}
                  </Show>
                </Show>
              </div>

              {/* Onboarding: no hay IA activa → guía de primeros pasos.
                  Se muestra tanto si no hay modelos instalados como si hay
                  pero ninguno está activado todavía. */}
              <Show when={sysOk() && !specOk()}>
                <div class="chat-div-max-width-7">
                  <div class="chat-div-font-size-8">{t('ui2.first_steps')}</div>
                  <div class="chat-div-display-9">
                    <div class="chat-div-display-10">
                      <div class="chat-div-width-11">1</div>
                      <div class="chat-div-font-size-12">
                        {t('ob.step1_pre')}<span class="chat-span-color-13">{t('ui2.ai_models')}</span>{t('ob.step1_post')}
                      </div>
                    </div>
                    <div class="chat-div-display-10">
                      <div class="chat-div-width-11">2</div>
                      <div class="chat-div-font-size-12">
                        <Show when={ollamaModels().length === 0} fallback={
                          <>{t("chat.tab_pre")}<span class="chat-span-color-14">{t("chat.specialists")}</span>{t("chat.tab_post")}</>
                        }>
                          {t('ob.step2_pre')}<span class="chat-span-color-14">{t('ui2.explore_models')}</span>{t('ob.step2_post')}
                        </Show>
                      </div>
                    </div>
                    <div class="chat-div-display-10">
                      <div class="chat-div-width-11">3</div>
                      <div class="chat-div-font-size-12">
                        {t('ob.step3')}
                      </div>
                    </div>
                  </div>
                  <button onClick={() => props.onOpenModels?.()}
                    class="btn btn-primary chat-button-width-15" 
                    >{t('ui2.go_models')}</button>
                </div>
              </Show>
              <Show when={sysOk() && specOk()}>
                <div class="welcome-chips">
                  <For each={quickPrompts()}>
                    {(p) => <button class="prompt-choice" onClick={() => send(p)}>
                      <span>{p}</span><span aria-hidden="true">↗</span>
                    </button>}
                  </For>
                </div>
                <button class="prompt-next" onClick={() => setSugKeys(pickSuggestions(sugKeys()))}>
                  <span aria-hidden="true">↻</span> {t('chat.more_prompts')}
                </button>
              </Show>
            </div>
            </Show>
          }
        >
          {/* Contenedor estrecho centrado tipo Claude */}
          <div class="chat-div-max-width-16">
            <Show when={hiddenBefore() > 0}>
              <button class="msg-older" onClick={mostrarAnteriores}>{t('cust.show_more').replace('{n}', hiddenBefore())}</button>
            </Show>
            <For each={visibleMsgs()}>
              {(msg) => <MessageBubble message={msg} />}
            </For>
            <Show when={props.codeView && !props.incognito?.() && activeConvId()}>
              <For each={threadRows().filter(th => th.parent === activeConvId() && th.folder_id === codeCfg().folderId)}>
                {th => <button class="thread-anchor" onClick={() => revealThread(th.id)}>
                  <span aria-hidden="true">↳</span> <b>{th.title}</b><small>{th.resolved ? tp('thr.resolved') : tp(threadStateKey(th.state))}</small>
                  <Show when={th.preview}><span class="anchor-preview">{th.preview}</span></Show>
                </button>}
              </For>
            </Show>
            <Show when={!chatState.isStreaming && sugs().items.length > 0}>
              <div class="sug-row" role="group" aria-label={t('sug.title')}>
                <For each={sugs().items}>{(it) => <button class="sug-chip" onClick={() => usarSugerencia(it)}>{it}</button>}</For>
              </div>
            </Show>
            <Show when={!props.codeView}><NextStepChips conv={() => activeConvId()} streaming={() => chatState.isStreaming} onAccept={(txt) => send(txt)} /></Show>
            <Show when={verBajar() && !atencion()}>
              <button class="jump-bottom" onClick={() => bajar()} aria-label={t('chat.jump_bottom')}>↓</button>
            </Show>
            <Show when={atencion()}>
              <button class="att-pill" data-testid="attention-pill" onClick={() => llevarA(atencion())}>
                <span class="att-pill-dot" aria-hidden="true" />{t('ui7.att_pending')}<span aria-hidden="true">↓</span>
              </button>
            </Show>
            <div ref={(el) => { endRef = el; queueMicrotask(() => vigilar(el.parentElement)) }} class="chat-div-height-17" />
          </div>
        </Show>
      </div>

      {/* Trace viewer — solo en Pro (en Lite siempre es single-IA, no aporta) */}
      <Show when={isPro() && !props.incognito?.() && chatState.messages.length > 0}>
        <div class="chat-div-max-width-18">
          <TraceViewer />
        </div>
      </Show>

      {/* Input estrecho y centrado */}
      <div class="composer-area chat-div-padding-19" >
        <div class="chat-div-max-width-20">

          {/* Paneles como modales centrados (no fuera de pantalla) */}
          <Show when={showLibrary()}>
            <PromptLibrary
                  onSelect={(content) => {
                    if (inputRef) {
                      histSet(content)
                      inputRef.style.height = 'auto'
                      inputRef.style.height = Math.min(inputRef.scrollHeight, 160) + 'px'
                      inputRef.focus()
                    }
                    setShowLibrary(false)
                  }}
                  onClose={() => setShowLibrary(false)}
                />
              </Show>
          <Show when={pendingNotes().length}>
            <details class="live5"><summary aria-live="polite">↳ <b>{pendingNotes().length}</b> {liveJob()?t('chat.queued'):t('chat.queue_edit')}</summary><div class="disclosure-grid"><div>
              <For each={pendingNotes()}>{n=><div><span>{n.text}</span>
                <Show when={n.failed||!liveJob()||n.job!==currentJob()}><button class="cq-btn" title={t('chat.queue_edit')} onClick={()=>{histSet([inputRef.value,n.text].filter(Boolean).join('\n'));discardNote(n.id);inputRef.focus()}}>↩</button></Show>
              </div>}</For>
            </div></div></details>
          </Show>
          <Show when={queue().length > 0}>
            {/* UX-010: cola sobre el campo de texto: chips translúcidos en blanco y negro, con editar, quitar y «enviar ahora».
                Solo texto: los adjuntos siguen en el compositor y nunca aparecen como elementos de la cola. */}
            <details class="live5"><summary>↳ <b>{queue().length}</b> {t('chat.queued')}</summary><div class="disclosure-grid"><div><div class="cq" aria-live="polite" role="status" data-testid="message-queue">
              <For each={queue()}>{(m, i) => (
                <div class="cq-item" data-testid="queue-item">
                  <b class="cq-n">{t('chat.queued')} {i() + 1}</b>
                  <Show when={editingQ() === i()} fallback={<span class="cq-text" title={m}>{m}</span>}>
                    <input class="cq-edit" value={m} aria-label={t('chat.queue_edit')} ref={(el) => queueMicrotask(() => el?.focus())}
                      onKeyDown={(e) => { if (e.key === 'Enter') { setQueue(q => editQueued(q, i(), e.currentTarget.value)); setEditingQ(-1) } else if (e.key === 'Escape') setEditingQ(-1) }}
                      onBlur={(e) => { setQueue(q => editQueued(q, i(), e.currentTarget.value)); setEditingQ(-1) }} />
                  </Show>
                  <button class="cq-btn" aria-label={t('chat.queue_edit')} title={t('chat.queue_edit')} onClick={() => setEditingQ(i())}>
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16v4z"/></svg>
                  </button>
                  <button class="cq-btn" aria-label={t('chat.queue_now')} title={t('chat.queue_now')} onClick={() => sendQueuedNow(i())}>
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19V5M5 12l7-7 7 7"/></svg>
                  </button>
                  <button class="cq-btn" aria-label={t('chat.queue_remove')} title={t('chat.queue_remove')} onClick={() => setQueue(q => q.filter((_, j) => j !== i()))}>
                    <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 3 L13 13 M13 3 L3 13" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
                  </button>
                </div>
              )}</For>
            </div></div></div></details>
          </Show>
          <Show when={files().length > 0}>
            <div class="chat-div-display-21">
              <For each={files()}>
                {(f, i) => (
                  <span class="chat-span-display-22">
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
                    <span class="chat-span-overflow-23">{f.name}</span>
                    <button onClick={() => setFiles(prev => prev.filter((_, j) => j !== i()))} class="chat-button-background-24" title={t("chat.remove")}>
                      <svg width="12" height="12" viewBox="0 0 16 16"><path d="M3 3 L13 13 M13 3 L3 13" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
                    </button>
                  </span>
                )}
              </For>
            </div>
          </Show>
          <Show when={showImages()}>
            <div class="settings-overlay" onClick={() => setShowImages(false)}>
              <div onClick={e => e.stopPropagation()}>
                <div class="chat-div-font-size-25">
                  {t17('chat.add_images_ui')}
                  <button aria-label={t('a11y.close')} title={t('a11y.close')} onClick={() => setShowImages(false)} class="chat-button-background-26">✕</button>
                </div>
                <ImageUpload onImages={setImages} />
              </div>
            </div>
          </Show>

          {/* INPUT BAR EXPANDIBLE — se agranda cuando showCfg está activo */}
          <Show when={runState() && cancelFn() && runState().status !== 'completed'}>
            <ActivityStrip state={runState()} onCancel={() => cancel()} />
            <RunInspector runId={runState().run_id} />
          </Show>
          <Show when={goalOpen()}><GoalBar convId={activeConvId() || 'agent'} /></Show>
          {/* UI7-CHAT: sin línea de estado ni medidor de contexto («contexto gastado», «evaluados») bajo el chat */}
          <Show when={accessReq()}>{(req) => (
            <div class="apc-host"><div ref={(el) => approvalWipe(el)} class="acc-card" role="alertdialog" aria-labelledby="acc-t" data-attention="pending" data-testid="folder-access-card">
              <div class="acc-ico" aria-hidden="true"><IconFolderPlus /></div>
              <div class="acc-main">
                <div class="acc-t" id="acc-t">{t('ui7.acc_title').replace('{name}', baseName(req().path))}</div>
                <div class="acc-sub">{t('ui7.acc_body')}</div>
                <code class="acc-path" title={req().path}>{req().path}</code>
                <Show when={req().error}><div class="acc-err" role="alert">{req().error}</div></Show>
                <div class="acc-actions">
                  <button class="btn btn-glass" data-testid="folder-access-skip" disabled={req().busy} onClick={() => seguirSinAcceso(req().prompt)}>{t('ui7.acc_skip')}</button>
                  <button class="btn btn-primary" data-testid="folder-access-grant" disabled={req().busy} onClick={() => concederAcceso(req().path, req().prompt)}>{req().busy ? t('ui7.acc_busy') : t('ui7.acc_grant')}</button>
                </div>
              </div>
            </div></div>
          )}</Show>
          <Show when={convFolder()}>{(f) => (
            <div class="acc-chip" data-testid="folder-chip" title={f().path}>
              <IconFolderPlus /><span>{t('ui7.acc_connected').replace('{name}', f().name)}</span>
              <button aria-label={t('ui7.acc_disconnect')} title={t('ui7.acc_disconnect')} onClick={desconectarCarpeta}>✕</button>
            </div>
          )}</Show>
          <div class="compose5" classList={{ improving: improving() }} ref={composerEl}>
            <Show when={improving()}><span class="improve-light" aria-hidden="true"><i /></span></Show>
            {/* Potencia de IA: el propio compositor se expande hacia arriba y aloja el contenido (una sola superficie de cristal) */}
            <div class="ias-inline" classList={{ open: cfgIn() }} inert={!cfgIn()}>
              <div class="ias-inline-clip">
                <Show when={showCfg()}>
                  <div class="ias-expand" classList={{'power-pop':!isPro() && !props.codeView && !!HTMLElement.prototype.showPopover}}
                    popover={!isPro() && !props.codeView && HTMLElement.prototype.showPopover ? 'manual' : undefined} role="dialog" aria-label={isPro() ? t('chat.cfg_title_pro') : t('chat.power_title')}>
                    <Show when={isPro()}><div class="pw-title">{t('chat.cfg_title_pro')}</div></Show>
                    <Show when={isPro() && forceModel()}>
                      <div class="pw-force">
                        <span>{t("chat.forcing_pre")}<b>{forceModel()}</b>{t("chat.forcing_post")}</span>
                        <button class="pw-link" onClick={() => setForceModel('')}>{t('ui2.back_auto')}</button>
                      </div>
                    </Show>
                    <ChatSettings level={chatCfg().specialist_levels?.generalist} onChange={setChatCfg} forceModel={forceModel()} setForceModel={setForceModel} ollamaModels={ollamaModels()} onApplied={closeCfg} />
                  </div>
                </Show>
              </div>
            </div>

            <InterruptedCard />
            <StylePicker />

            {/* Indicador de búsqueda web: sin esto, el usuario no descubre que
                existe el interruptor y solo ve a la IA decir "no puedo buscar". */}
            <Show when={!props.incognito?.() && !networkEgress() && !webViaMcp()}>
              <div class="chat-div-display-27">
                <Icon name="globe" class="chat-globe" />
                <span>{t('chat.web_off_hint')}</span>
                <button onClick={() => props.onOpenModels?.('capabilities')}
                        class="chat-button-background-28">
                  {t('chat.web_off_cta')}
                </button>
              </div>
            </Show>

            {/* Respuesta de /help y /skills (no va al modelo) */}
            <Show when={slashNote()}>
              <div class="slash-note" role="status">
                <pre>{slashNote()}</pre>
                <button class="mac-iconbtn sm" aria-label={t('common.close')} onClick={() => setSlashNote('')}>×</button>
              </div>
            </Show>
            {/* MCP-PROMPTS: argumentos del prompt elegido; al aceptar se inserta como borrador */}
            <Show when={mcpForm()}>
              <form class="mcp-form" onSubmit={(e) => { e.preventDefault(); insertMcpDraft() }}>
                <div class="mcp-form-head"><b>/{mcpForm().cmd.name}</b><span class="cmp-tag">{t('slash.mcp_tag')}</span>
                  <button type="button" class="mac-iconbtn sm" aria-label={t('common.cancel')} onClick={() => setMcpForm(null)}>×</button></div>
                <Show when={mcpForm().cmd.description}><div class="mcp-form-desc">{mcpForm().cmd.description}</div></Show>
                <Show when={mcpForm().cmd.trusted !== true}>
                  <div class="mcp-form-warn" role="note">{t('slash.mcp_untrusted')}</div>
                  <label class="mcp-form-ack"><input type="checkbox" checked={mcpForm().ack} onChange={e => setMcpForm({ ...mcpForm(), ack: e.target.checked })} /> {t('slash.mcp_ack')}</label>
                </Show>
                <For each={mcpForm().cmd.arguments || []}>{(a) => (
                  <label class="mcp-form-field"><span>{a.name}{a.required ? ` · ${t('slash.mcp_required')}` : ''}</span>
                    <input type="text" value={mcpForm().values[a.name] || ''} placeholder={a.description || ''} maxLength={4000}
                           onInput={e => setMcpForm({ ...mcpForm(), values: { ...mcpForm().values, [a.name]: e.target.value } })} />
                  </label>
                )}</For>
                <Show when={mcpForm().error}><div class="mcp-form-warn" role="alert">{mcpForm().error}</div></Show>
                <button type="submit" class="mcp-form-go" disabled={mcpForm().busy || !mcpCanSubmit(mcpForm().cmd, mcpForm().values, mcpForm().ack)}>{t('slash.mcp_insert')}</button>
              </form>
            </Show>
            {/* Lista de comandos «/» o de archivos «@» (una sola, accesible) */}
            <Show when={popup()}>
              <div id="cmp-list" class="cmp-pop" role="listbox" aria-label={t(popup().kind === 'slash' ? 'slash.list_cmds' : 'slash.list_files')}>
                <For each={popup().items}>{(c, i) => (
                  <div id={`cmp-opt-${i()}`} role="option" aria-selected={i() === popup().sel} class="cmp-opt" classList={{ on: i() === popup().sel }}
                       onMouseDown={e => { e.preventDefault(); popup().kind === 'slash' ? applySlash(c) : applyMentionHit(c) }}
                       onMouseEnter={() => (popup().kind === 'slash' ? setSlashSel(i()) : setMentionSel(i()))}>
                    <Show when={popup().kind === 'slash'} fallback={<span class="cmp-name">@{c.path}</span>}>
                      <span class="cmp-name">/{c.name}</span>
                      <Show when={c.source === 'skill'}><span class="cmp-tag">{t('slash.skill')}</span></Show>
                      <Show when={c.source === 'mcp'}><span class="cmp-tag">{t('slash.mcp_tag')}</span></Show>
                      <span class="cmp-desc">{c.description}</span>
                    </Show>
                  </div>
                )}</For>
              </div>
            </Show>

            {/* Textarea y botón de envío */}
            <div class="u4-compose">
              <div class="plus-wrap">
                <button ref={plusBtn} class={`plus-btn${plusOpen() ? ' on' : ''}`} aria-haspopup="menu" aria-expanded={plusOpen()} title={t('chat.more')} aria-label={t('chat.more')}
                  onClick={() => setActionMenu(plusOpen()?'':'attach')}>
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>
                  <Show when={files().length + images().length > 0}><i class="plus-dot" /></Show>
                </button>
                <Show when={!props.codeView}>
                  <button class="ui-icon-btn" data-testid="prompt-library" aria-label={t('chat.m_prompts')}
                    onClick={() => { setShowLibrary(true); closeCfg(); setShowImages(false) }}><IconBook /></button>
                  <button class="ui-icon-btn" data-testid="chat-modes" ref={modesBtn} aria-haspopup="menu"
                    aria-expanded={actionMenu()==='modes'} aria-label={t('ui13.modes')} classList={{on:agentMode() || imageMode() || voiceMode()}}
                    onClick={() => setActionMenu(actionMenu()==='modes'?'':'modes')}><IconTools /></button>
                </Show>
                <Show when={actionMenu()} keyed>{kind => <ItemMenu anchor={kind==='attach'?plusBtn:modesBtn} kind={kind}
                  label={t(kind==='attach'?'chat.more':'ui13.modes')} placement="top-start" items={actionItems()}
                  onClose={()=>setActionMenu('')} onPick={pickAction}/>}</Show>
              </div>
              <textarea
                ref={inputRef}
                placeholder={placeholder()}
                readOnly={improving() || rewriting()} aria-busy={improving()}
                disabled={!canSend() && !chatState.isStreaming}
                onInput={onInput}
                onKeyDown={onKey}
                data-composer="true" aria-haspopup="listbox" aria-autocomplete="list" aria-label={placeholder()}
                aria-controls={popup() ? 'cmp-list' : undefined}
                aria-activedescendant={popup() ? `cmp-opt-${popup().sel}` : undefined}
                onPaste={onPaste}
                rows={1}
                class="chat-textarea-flex-29"
              />
              <Show when={!props.codeView}><ChatActionBtn label={isPro() ? 'IAs' : forceModel() || (chatCfg().specialist_levels?.generalist ? t('cs.lvl_' + chatCfg().specialist_levels.generalist) : 'Auto')} title={isPro() ? t('chat.cfg_btn_title_pro') : t('chat.power_btn_title')} active={showCfg()} onClick={() => { showCfg() ? closeCfg() : openCfg(); setShowImages(false); setShowLibrary(false) }} dataPower><Show when={!isPro()} fallback={<IconSliders />}><OrbitIcon level={(forceModel() ? boostLevel(forceModel()) : chatCfg().specialist_levels?.generalist) || 'auto'} /></Show></ChatActionBtn></Show>
              <Suspense fallback={null}><ExportButton library={() => {setShowLibrary(true);closeCfg();setShowImages(false)}} /></Suspense>
              <Show when={canImprove() && !chatState.isStreaming}>
                <button class="ui-icon-btn" data-testid="improve-draft" classList={{ on: improving() }} disabled={rewriting()} title={t(improving() ? 'common.cancel' : 'chat.m_improve')} aria-label={t(improving() ? 'common.cancel' : 'chat.m_improve')} onClick={() => improving() ? cancelImprovement() : improvePrompt()}><IconWand /></button>
              </Show>
              <Show when={micAvailable()}>
                <button class={`mic-btn${rec() || voiceBusy() ? ' on' : ''}`} title={rec() ? t('voice.stop') : t('voice.dictate')} aria-label={rec() ? t('voice.stop') : t('voice.dictate')}
                  aria-pressed={!!rec()} onClick={toggleMic}><IconMic rec={!!rec()} /></button>
              </Show>
              <button data-send-btn class="send-mac" classList={{ ready: canSend() || canImprove(), stop: chatState.isStreaming && !canImprove() }}
                onClick={() => chatState.isStreaming && !inputRef.value.trim() ? cancel() : send()}
                disabled={!canSend() && !chatState.isStreaming}
                title={chatState.isStreaming && !canImprove() ? t('chat.stop') : t('chat.send_enter')} aria-label={chatState.isStreaming && !canImprove() ? t('chat.stop') : t('chat.send_enter')}
              >
                <svg class="send-mac-arrow" viewBox="0 0 20 20" aria-hidden="true"><path d="M10 15.5V4.8M5.2 9.4 10 4.6l4.8 4.8" /></svg>
                <span class="send-mac-stop" aria-hidden="true" />
              </button>
            </div>
          </div>

          {/* En Code, la fila de entorno · carpeta · modelo · permisos (como Claude Code) */}
          <Show when={folderBusy()?.busy && folderBusy().conv === activeConvId() && (!props.codeView || !folderBusy().busy.folder)}>
            <div class="busy-inline" role="alert">
              <span>{t('err.folder_busy')}</span>
              <button onClick={() => { const p = folderBusy().prompt; setFolderBusy(null); send(p) }}>{t('act.retry')}</button>
              <button onClick={() => { if (!inputRef.value) histSet(folderBusy().prompt); setFolderBusy(null) }}>{t('common.close')}</button>
            </div>
          </Show>
          <Show when={props.codeView && folderBusy()?.busy?.folder && folderBusy().conv === activeConvId()}>
            <CodeBusyNotice busy={folderBusy().busy} onClose={() => setFolderBusy(null)} onFolders={() => import('../stores/codeFolders.js').then((m) => m.loadFolders())}
              onRetry={() => { const p = folderBusy()?.prompt; setFolderBusy(null); if (p) { popLastTurn(); send(p) } }} />
          </Show>
          <Show when={props.codeView}><CodeComposerBar model={forceModel()} level={!isPro() && !forceModel() && chatCfg().specialist_levels?.generalist} onPower={()=>showCfg()?closeCfg():openCfg()} /></Show>
          {/* Footer con botones de acción */}
          <div class="chat-div-display-30" classList={{ 'cmp-foot-code': props.codeView }}>
            {/* VIS-07: el estado (dictado, transcribiendo, modo imagen, mejorar…) ocupa el sitio de la pista en la fila de abajo
                en vez de añadir una línea: así el compositor y Enviar/Detener no suben 22 px cuando aparece. */}
            <Show when={rec() || voiceBusy() || voiceErr() || imageMode() || voiceNeedsModel() || improving() || improveUndo() != null}
              fallback={<Show when={!props.codeView}><span class="chat-span-font-size-31">{t("chat.send_hint")}</span></Show>}>
              <div class="vc-status vc-inline" role="status" aria-live="polite">
                <Show when={rec()}><span class="vc-dot" />{t('voice.listening')}</Show>
                <Show when={voiceBusy()}>{t('voice.transcribing')}</Show>
                <Show when={voiceNeedsModel() && !rec()}>
                  <span class="chat-span-color-32">{t('voice.needs_model')} </span>
                  <button class="mx-link" onClick={() => { setVoiceNeedsModel(false); window.dispatchEvent(new CustomEvent('andromeda:open-settings', { detail: 'voice' })) }}>{t('voice.open_settings')}</button>
                </Show>
                <Show when={improving()}>{t('improve.working')}</Show>
                <Show when={improveUndo() != null && !improving()}>{t('improve.done')} <button class="mx-link" onClick={undoImprove}>{t('improve.undo')}</button></Show>
                <Show when={!rec() && !voiceBusy() && voiceErr()}><span class="chat-span-color-32">{voiceErr()}</span></Show>
                <Show when={imageMode() && !rec() && !voiceBusy() && !voiceErr()}>{t('img.mode_hint')}</Show>
              </div>
            </Show>
            <div class="chat-div-display-33">
              {/* Adjuntar archivos / carpetas (se abren desde el menú +) */}
              <input ref={fileInputRef} type="file" multiple class="chat-input-display-34" onChange={e => { onPickFiles(e.currentTarget.files); e.currentTarget.value='' }} />
              <input ref={folderInputRef} type="file" attr:webkitdirectory="true" attr:directory="true" multiple class="chat-input-display-34" onChange={e => { onPickFiles(e.currentTarget.files); e.currentTarget.value='' }} />
              <Show when={specOk() && isPro()}>
                <span class="chat-span-font-size-35">
                  <span class="chat-span-width-36" />
                  {health()?.specialists?.active} IA{health()?.specialists?.active !== 1 ? 's' : ''}
                </span>
              </Show>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

function ChatActionBtn(props) {
  return (
    <button
      onClick={props.onClick}
      title={props.title}
      aria-label={props.label ? props.label + " · " + props.title : props.title}
      aria-expanded={props.dataPower ? !!props.active : undefined}
      aria-haspopup={props.dataPower ? 'dialog' : undefined}
      data-power-btn={props.dataPower ? '' : undefined}
      disabled={props.disabled}
      data-view="chat-0" style={`--chat-0-border:1px solid ${props.active?'var(--glass-border)':'transparent'};--chat-0-background:${props.active?'var(--glass-bright)':'var(--hover-surface)'};--chat-0-color:${props.active?'var(--text-1)':'var(--text-3)'}`}
    >
      {props.children}
      <Show when={props.label}><span>{props.label}</span></Show>
    </button>
  )
}

// Iconos de línea coherentes con el resto de Andromeda (stroke currentColor)
function IconWand() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m15 4 5 5L9 20l-5-5z"/><path d="M18 3v3M16.5 4.5h3M5 3v2M4 4h2"/></svg>
  )
}

function IconPalette() {
  return <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3a9 9 0 1 0 0 18c1.1 0 1.8-.8 1.8-1.7 0-.5-.2-.9-.5-1.2-.3-.3-.5-.7-.5-1.2 0-.9.7-1.6 1.6-1.6H16a5 5 0 0 0 5-5c0-3.9-4-7.3-9-7.3z"/><circle cx="7.5" cy="11" r="1"/><circle cx="10.5" cy="7" r="1"/><circle cx="15.5" cy="7.5" r="1"/></svg>
}
function IconMic(p) {
  return <svg width="14" height="14" viewBox="0 0 24 24" fill={p.rec ? 'currentColor' : 'none'} stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>
}
function IconSwap() { return <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 7h12l-3-3M17 17H5l3 3"/></svg> }
function IconSpeaker() {
  return <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/></svg>
}
function IconBook() {
  return <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>
}
function IconImage() {
  return <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2.5"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-4.5-4.5L5 21"/></svg>
}
function IconTools() {
  return <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.4 2.4-2.6-.6-.6-2.6z"/></svg>
}
function IconSliders() {
  return <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/></svg>
}
function IconTrash() {
  return <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>
}
function IconPaperclip() {
  return <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/></svg>
}
function IconPlus() { return <Icon name="plus" size={16} /> }
function IconFolderPlus() {
  return <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><line x1="12" y1="11" x2="12" y2="17"/><line x1="9" y1="14" x2="15" y2="14"/></svg>
}
