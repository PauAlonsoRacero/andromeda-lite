let source
const enabled=()=>!!document.startViewTransition&&!document.body.classList.contains('no-anim')&&!matchMedia('(prefers-reduced-motion: reduce)').matches
function move(node,action,back=false){
  let active=back?document.querySelector('.preview-panel'):node
  if(!active||!node.isConnected||!enabled()){action();return}
  active.style.viewTransitionName='andromeda-file'
  const transition=document.startViewTransition(()=>{
    active.style.removeProperty('view-transition-name')
    action()
    active=back?node:document.querySelector('.preview-panel')
    if(active)active.style.viewTransitionName='andromeda-file'
  })
  transition.finished.finally(()=>active?.style.removeProperty('view-transition-name'))
}
export function fromCard(node,open){
  source=new WeakRef(node)
  move(node,open)
}
export function toCard(close){
  const node=source?.deref()
  source=null
  if(!node?.isConnected||!enabled())return false
  move(node,close,true)
  return true
}
