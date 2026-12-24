import {createSignal} from 'solid-js'
import axios from 'axios'

// Never resubmit an unconfirmed adjustment as a separate task.
export const [notes,setNotes]=createSignal([])
export function discardNote(id){setNotes(ns=>ns.filter(n=>n.id!==id))}
export function acknowledgeNotes(job,ids){
  setNotes(ns=>ns.filter(n=>n.job!==job||!ids.includes(n.id)))
}
const chains = new Map()
function schedule(note){
  const {job,conv,id,text}=note
  const post=(chains.get(job)||Promise.resolve()).then(async()=>{
    try {
      await axios.post('/api/agent/jobs/'+encodeURIComponent(job)+'/clarify',{conv,id,text},{timeout:10000})
    } catch {
      setNotes(ns=>ns.map(n=>n.id===id?{...n,failed:true}:n))
    }
  })
  chains.set(job,post)
  post.finally(()=>{if(chains.get(job)===post)chains.delete(job)})
}
export function bindNotes(key,job){
  if(!key)return
  setNotes(ns=>ns.map(n=>{
    if(n.job!==key)return n
    const bound={...n,job}
    schedule(bound)
    return bound
  }))
}
export function submitNote(job,conv,text){
  const id=Array.from(crypto.getRandomValues(new Uint32Array(4)),x=>x.toString(36)).join('')
  const note={job,conv,id,text}
  setNotes(ns=>[...ns,note])
  if(!job.startsWith('launch-'))schedule(note)
}
