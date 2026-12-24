import { t } from '../stores/i18n.js'

export function ask(message, kind = 'confirm') {
  return new Promise(resolve => {
    const trigger = document.activeElement
    const dialog = document.createElement('dialog')
    dialog.className = 'and-dialog'
    const form = document.createElement('form')
    form.method = 'dialog'
    const label = document.createElement('p')
    label.textContent = message
    label.id = 'question-' + crypto.randomUUID()
    dialog.setAttribute('aria-labelledby', label.id)
    form.append(label)
    const input = document.createElement('input')
    if (kind === 'password') {
      input.type = 'password'
      input.autocomplete = 'off'
      input.className = 'mac-field'
      input.setAttribute('aria-labelledby', label.id)
      form.append(input)
    }
    const actions = document.createElement('footer')
    const cancel = document.createElement('button')
    cancel.type = 'button'
    cancel.className = 'btn btn-glass'
    cancel.textContent = t('common.cancel')
    cancel.onclick = () => dialog.close()
    if (kind !== 'notice') actions.append(cancel)
    const accept = document.createElement('button')
    accept.className = 'btn btn-primary'
    accept.value = 'yes'
    accept.textContent = t('imp.s_confirm')
    actions.append(accept)
    form.append(actions)
    dialog.append(form)
    dialog.onkeydown = event => event.stopPropagation()
    dialog.onclose = () => {
      const confirmed = dialog.returnValue === 'yes'
      const result = kind === 'password' ? (confirmed ? input.value : '') : confirmed
      input.value = ''
      dialog.remove()
      trigger?.focus({ preventScroll: true })
      resolve(result)
    }
    document.body.append(dialog)
    dialog.showModal()
    if (kind === 'password') input.focus()
    else if (kind === 'confirm') cancel.focus()
  })
}
