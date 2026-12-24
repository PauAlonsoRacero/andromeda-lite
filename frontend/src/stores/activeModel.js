/**
 * activeModel.js — Modelo que el usuario ha elegido a mano en «AI power» ('' = automático).
 * Lo escribe el chat y lo lee el indicador de estado del sistema, para que Ollama muestre
 * el modelo en uso y no simplemente el primero que Ollama tenga cargado en memoria.
 */
import { createSignal } from 'solid-js'
export const [forcedModel, setForcedModel] = createSignal('')
