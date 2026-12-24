// i18n.js — Internacionalización de Andromeda.
// Idiomas: es, en, de, zh, fr, ca. VIS-11: los textos viven en src/i18n/<idioma>.js y se cargan bajo demanda
// (solo el idioma activo entra al arrancar). index.jsx espera a `loadLang(lang())` antes de montar la interfaz.
// El idioma elegido cambia (1) la interfaz y (2) el idioma en que responden las IAs
// (se envía una instrucción de idioma en el system prompt, ver core/identity del backend
// vía la cabecera/preferencia que Andromeda adjunta a cada petición).

import { createSignal } from 'solid-js'

export const LANGS = [
  { id: 'es', label: 'Español',  flag: 'ES' },
  { id: 'en', label: 'English',  flag: 'EN' },
  { id: 'de', label: 'Deutsch',  flag: 'DE' },
  { id: 'zh', label: '中文',      flag: 'ZH' },
  { id: 'fr', label: 'Français', flag: 'FR' },
  { id: 'ca', label: 'Català',   flag: 'CA' },
]

// Nombre del idioma para instruir a las IAs (en su propio idioma destino)
export const LANG_AI_NAME = {
  es: 'español', en: 'English', de: 'Deutsch', zh: '中文 (Chinese)', fr: 'français', ca: 'català',
}

const STORAGE_KEY = 'andromeda_lang'
function initialLang() {
  // Orden: lo que el usuario eligió > idioma del sistema > inglés.
  // El inglés es el defecto porque es el idioma de mayor alcance para una
  // herramienta de desarrollo distribuida internacionalmente.
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    if (saved && LANGS.some(l => l.id === saved)) return saved
    const nav = (navigator.language || 'en').slice(0, 2)
    return LANGS.some(l => l.id === nav) ? nav : 'en'
  } catch { return 'en' }
}

export const [lang, setLangSignal] = createSignal(initialLang())

// Una elección explícita posterior tiene prioridad sobre una carga en curso.
let languageRequest = 0
export async function setLang(id) {
  if (!LANGS.some(l => l.id === id)) return false
  const request = ++languageRequest
  try { await loadLang(id) } catch { return false }    // UX-015: si el trozo del idioma no carga, se conserva el idioma actual (sin claves crudas)
  if (request !== languageRequest) return false
  setLangSignal(id)
  try {
    localStorage.setItem(STORAGE_KEY, id)
    document.documentElement.lang = id
    // Persistir también como preferencia para el backend (idioma de las IAs)
    fetch('/api/settings/language', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ language: id }),
    }).catch(() => {})
    // Respaldo en el estado de UI persistente (clave para el binario de escritorio)
    fetch('/api/uistate/andromeda_lang', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ value: id }),
    }).catch(() => {})
  } catch {}
  return true
}

/** Rehidrata el idioma desde el backend al arrancar (binario de escritorio). */
export async function hydrateLangFromBackend() {
  const atStart = languageRequest
  try {
    const r = await fetch('/api/uistate/andromeda_lang')
    if (!r.ok) return
    const { value } = await r.json()
    if (atStart !== languageRequest) return
    // No publicar el idioma del navegador hasta leer la preferencia del disco.
    // Una lectura fallida deja intactos tanto la caché como el perfil.
    return await setLang(LANGS.some(l => l.id === value) ? value : lang())
  } catch {}
}

// ── Diccionarios (VIS-11) ──
// Un módulo por idioma; Vite los separa en trozos propios. Claves con punto. Todos los idiomas tienen las MISMAS claves
// (tests/test_v10_vis11_i18n.py y test/i18n_parity.test.mjs); si aun así faltara una, se cae al inglés ya cargado y,
// en último caso, a la propia clave.
const LOADERS = {
  es: () => import('../i18n/es.js'),
  en: () => import('../i18n/en.js'),
  de: () => import('../i18n/de.js'),
  zh: () => import('../i18n/zh.js'),
  fr: () => import('../i18n/fr.js'),
  ca: () => import('../i18n/ca.js'),
}
const DICT = {}
const [dictVersion, setDictVersion] = createSignal(0)

/** Carga (una vez) el diccionario de `id`. Devuelve el diccionario. */
export async function loadLang(id) {
  if (!LOADERS[id]) id = 'en'
  if (!DICT[id]) {
    DICT[id] = (await LOADERS[id]()).default
    setDictVersion(v => v + 1)                         // los t() ya pintados se recalculan
  }
  return DICT[id]
}

/** Solo para pruebas y herramientas: registra un diccionario ya cargado. */
export function _registerDict(id, dict) { DICT[id] = dict; setDictVersion(v => v + 1) }

// Helper reactivo de traducción. Uso: t('nav.projects')
export function t(key) {
  dictVersion()
  const l = lang()
  return (DICT[l] && DICT[l][key]) || (DICT.en && DICT.en[key]) || key
}
