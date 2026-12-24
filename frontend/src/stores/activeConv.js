// activeConv.js — 16-dic: id de la conversación abierta, compartido por chat.js y agent.js sin importarse entre sí.
// El estado de cada respuesta en curso (texto en vivo, pasos del agente) va POR CONVERSACIÓN: cambiar de chat nunca mezcla respuestas.
import { createSignal } from 'solid-js'

export const [activeConvId, setActiveConvId] = createSignal(null)
