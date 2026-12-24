/** Nombre de un panel de Andromeda Code. */
import { t } from '../stores/i18n.js'
import { tp } from './pmnText.js'

export const paneLabel = (k) => (k === 'agents' ? tp('pmn.ag_tab') : t(k === 'context' ? 'ctx.title' : `ux.code.tab_${k}`))
