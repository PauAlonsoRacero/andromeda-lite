// ECO-06: abrir/cerrar el asistente de importación desde cualquier sitio (Personalizar, paleta, pantalla inicial).
import { createSignal } from 'solid-js'
export const [importWizardOpen, setImportWizardOpen] = createSignal(false)
export const openImportWizard = () => setImportWizardOpen(true)
export const closeImportWizard = () => setImportWizardOpen(false)
