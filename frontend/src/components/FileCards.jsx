/** FileCards.jsx — Tarjetas de los archivos de una respuesta (chat, Code e hilos). Si son muchas, las primeras y «Ver N más». */
import { For, Show, createSignal } from 'solid-js'
import { tp } from '../services/pmnText.js'
import { headCards } from '../services/fileCard.js'
import FileCard from './FileCard.jsx'

export default function FileCards(props) {
  const [all, showAll] = createSignal(false)
  const split = () => headCards(props.files)
  return (
    <>
      <For each={all() ? [...split().head, ...split().rest] : split().head}>{file => <FileCard file={file} />}</For>
      <Show when={!all() && split().rest.length}>
        <button type="button" class="ui-btn sm" data-testid="files-more" onClick={() => showAll(true)}>{tp('pmn.out.more').replace('{n}', split().rest.length)}</button>
      </Show>
    </>
  )
}
