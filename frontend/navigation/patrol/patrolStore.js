import {patrolMap} from '../../app/workspaceRoutes.js'
import {sensorRequest} from '../../app/workspace.js'

// The standalone data server mounts at /. Dashboard pages share the same proxy.
function request(data,query=''){
  const prefix=location.pathname==='/'?'':'/sensors'
  return sensorRequest(prefix+'/patrols'+query,data)
}

export function bindingKey(binding){
  if(!binding)return ''
  const {kind,id,version,frame}=binding
  if(frame!=='map'||!['scene','grid'].includes(kind)||!id||!/^[a-f0-9]{64}$/.test(version))return ''
  return JSON.stringify([kind,id,version,frame])
}

export function sameBinding(a,b){
  const key=bindingKey(a)
  return !!key&&key===bindingKey(b)
}

export const loadPatrols=(deleted=false)=>request(undefined,deleted?'?deleted=1':'')
export const savePoints=(binding,points,revision)=>request({op:'points',binding,points,revision})
export const savePatrol=(kind,item,revision)=>request({op:kind,item,revision})
export const saveResult=item=>request({op:'result',item})
export const loadResult=(id,deleted=false)=>request(undefined,'?id='+encodeURIComponent(id)+(deleted?'&deleted=1':''))

export function patrolLink(item,bench){
  if(!item?.binding||item.deleted||!['route','point'].includes(item.type))return ''
  const b=item.binding
  const url=new URL(b.kind==='scene'?bench.links.lab:patrolMap(bench.links,b.id),location.href)
  url.searchParams.set(item.type==='point'?'patrolPoint':'patrolRoute',item.id)
  return url.href
}

export async function patrolAction(op,rows,revision,name){
  const result=await request({op,revision,name:op==='rename'?name:undefined,rows:rows.map(({id,type})=>({id,type}))})
  if(op==='export'){
    const file=new Blob([JSON.stringify(result,null,2)],{type:'application/json'})
    const a=document.createElement('a')
    a.href=URL.createObjectURL(file)
    a.download='AS2-patrol-'+rows[0].id.slice(0,8)+'.json'
    a.click()
    setTimeout(()=>URL.revokeObjectURL(a.href),1000)
  }
  return result
}
