import {computed,shallowRef,ref,watch} from 'vue'
import {bindingKey,loadPatrols,savePoints,savePatrol,patrolAction} from './patrolStore.js'

export function usePatrolCatalog(key,binding,onChange){
  const store=shallowRef(null),busy=ref(false),notice=ref('')
  const matches=item=>key.value&&bindingKey(item.binding)===key.value
  const points=computed(()=>store.value?.points.filter(matches)||[])
  const byId=computed(()=>new Map(points.value.map(p=>[p.id,p])))
  const routes=computed(()=>store.value?.routes.filter(matches)||[])
  let revision=0
  async function sync(request,done){
    if(!key.value||busy.value)return
    const ticket=++revision
    busy.value=true
    notice.value=''
    try{
      const data=await request()
      if(ticket!==revision)return
      const previous=byId.value
      store.value=data
      busy.value=false
      if(previous.size)onChange(previous,byId.value)
      done?.(data.saved)
    }catch(e){if(ticket===revision)notice.value=e.message}
    finally{if(ticket===revision)busy.value=false}
  }
  function refresh(){return sync(loadPatrols)}
  function write(kind,item,done){
    if(!store.value)return
    return sync(()=>kind==='points'?savePoints(binding.value,item,store.value.revision):
      savePatrol(kind,{...item,binding:binding.value},store.value.revision),done)
  }
  function trash(type,ids,done){
    if(!store.value||!ids.length)return
    return sync(async()=>{
      await patrolAction('trash',ids.map(id=>({type,id})),store.value.revision)
      return loadPatrols()
    },done)
  }
  watch(key,()=>{
    ++revision
    store.value=null
    busy.value=false
    notice.value=''
    refresh()
  },{immediate:true})
  return {points,byId,routes,store,busy,notice,write,trash,refresh}
}
