// ADV-DIAG · Navegación compartida de «Diagnóstico avanzado»: la barra de progreso global puede abrir la prueba en curso desde cualquier pantalla.
import { createSignal } from 'solid-js'

export const [advMode, setAdvMode] = createSignal('basic')          // Diagnóstico: 'basic' | 'advanced'
export const [advSection, setAdvSection] = createSignal('status')   // status | usage | tests | findings | reports
export const [advRun, setAdvRun] = createSignal(null)               // prueba abierta en Pruebas
export const [advNewReport, setAdvNewReport] = createSignal(false)  // abrir la hoja «Nuevo informe» al entrar en Informes

export function advGo(section, runId) {
  setAdvMode('advanced')
  setAdvSection(section)
  if (runId) setAdvRun(runId)
  window.dispatchEvent(new CustomEvent('adv-diag:go'))
}
