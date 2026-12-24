/**
 * RichBlock.jsx — Gráficos, animaciones y cuestionarios declarativos de la respuesta (```chart, ```motion, ```quiz, ```flashcards).
 * PERF-2: MessageBubble lo carga bajo demanda (lazy) solo cuando aparece uno de esos bloques; así InlineViz, QuizBlock,
 * chartspec.js y quizspec.js no viajan en el JS que pinta la aplicación. Si el JSON no es válido se ve `props.fallback`
 * (el bloque de código normal). `open`: gráfico que el modelo aún está escribiendo; se dibuja lo que ya es fiable, sin acciones.
 */
import { Match, Show, Switch, lazy } from 'solid-js'
import ChartBlock from './ChartBlock.jsx'
import InlineViz from './viz/InlineViz.jsx'
import { Quiz, Flashcards } from './QuizBlock.jsx'
import { parseRich } from '../services/richblocks.js'
import { parsePartial } from '../services/vizops.js'

const MotionBlock = lazy(() => import('./viz/MotionBlock.jsx'))

export default function RichBlock(props) {
  const lang = () => String(props.lang || '').toLowerCase()
  const rich = () => parseRich(props.lang, props.content)
  return (
    <Switch fallback={
      <Show when={rich()} fallback={props.fallback}>
        {(r) => r().kind === 'chart' ? <InlineViz spec={r().spec} />
          : r().kind === 'quiz' ? <Quiz spec={r().spec} /> : <Flashcards spec={r().spec} />}
      </Show>}>
      <Match when={props.open}><Show when={parsePartial(props.content)} fallback={props.fallback}>{(s) => <ChartBlock spec={s()} />}</Show></Match>
      <Match when={lang() === 'motion'}><MotionBlock content={props.content} fallback={props.fallback} /></Match>
    </Switch>
  )
}
