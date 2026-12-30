import {useEventListener} from '@vueuse/core'

export function selectionKeysActive(root,e){
  return !e.isComposing&&root.value?.getClientRects().length&&
    !document.querySelector('dialog[open],:popover-open,:is(select:open)')
}

export function useSelectionKeys(root,batch,count){
  useEventListener(window,'keydown',e=>{
    if(!batch.value||!selectionKeysActive(root,e)||
      e.target.closest?.('input:not([type=checkbox]),textarea,select,[contenteditable]'))return
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='a'){
      e.preventDefault()
      batch.value.select(Array.from({length:count()},(_,i)=>i))
    }else if(e.key==='Escape')batch.value.exit()
  })
}
