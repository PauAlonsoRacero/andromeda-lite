/** Controles compartidos de los ajustes (interruptor y fila con descripción). */
import { createContext, useContext, createUniqueId, Show } from 'solid-js'

const LabelCtx = createContext(null)    // SettingRow publica el id de su título; el interruptor lo usa como nombre accesible

export function Toggle(props) {
  const labelId = useContext(LabelCtx)
  return (
    <button
      class="sw" classList={{ on: !!props.checked }}
      role="switch" aria-checked={!!props.checked} aria-labelledby={labelId || undefined} aria-label={labelId ? undefined : props.label}
      disabled={props.disabled} onClick={() => props.onChange(!props.checked)}
    ><span class="sw-knob" /></button>
  )
}

export function SettingRow(props) {
  const id = createUniqueId()
  return (
    <LabelCtx.Provider value={`sr-${id}`}>
      <div class="set-row">
        <div class="set-row-text">
          <div id={`sr-${id}`} class="set-row-title">{props.title}</div>
          <Show when={props.desc}><div class="set-row-desc">{props.desc}</div></Show>
        </div>
        <div class="set-row-ctl">{props.children}</div>
      </div>
    </LabelCtx.Provider>
  )
}
