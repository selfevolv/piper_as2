import base from '../shared/styles/sensors.css?url'
import nav from '../simulation/session/navigation.css?url'
import physics from '../simulation/session/physics.css?url'
import dark from '../shared/styles/dark.css?url'
import drive from '../control/drive/drive.css?url'
import platform from '../shared/styles/platform.css?url'
import workspace from '../shared/styles/workspace.css?url'
import mapping from '../mapping/workspace/mapping.css?url'
import center from '../data/library/data-center.css?url'
import diagnostics from '../communication/diagnostics/webrtc.css?url'
import sidebar from '../shared/styles/sidebar.css?url'
import as2 from '../shared/styles/as2.css?url'

// Keep a stable cascade. Only activate a sheet once its view is mounted.
const order=[sidebar,as2,diagnostics,base,physics,nav,drive,platform,workspace,mapping,center,dark]
const sheets=new Map()

function load(url){
  if(sheets.has(url))return sheets.get(url).ready
  const link=document.createElement('link')
  link.rel='stylesheet'
  link.media='not all'
  link.href=url
  const ready=new Promise((resolve,reject)=>{
    link.onload=()=>resolve()
    link.onerror=()=>{
      link.remove()
      sheets.delete(url)
      reject(Error('Unable to preload CSS: '+url))
    }
  })
  const next=order.slice(order.indexOf(url)+1).find(key=>sheets.has(key))
  sheets.set(url,{link,ready})
  document.head.insertBefore(link,sheets.get(next)?.link??null)
  return ready
}

function styles(name,page){
  const primary={diagnostics:[sidebar,as2,diagnostics],navigation:[nav],physics:[base,physics],driving:[drive]}
  const surface=name==='navigation'&&page!=='physics'?'navigation':page
  return [...(primary[surface]||[base]),platform,workspace,...(name==='data'?[mapping,center]:[])]
}

export function prepareStyles(name,page){
  return Promise.all([...styles(name,page),dark].map(load))
}

export function applyStyles(name,page,theme){
  const active=new Set(styles(name,page))
  if(theme==='dark')active.add(dark)
  for(const [url,{link}] of sheets){
    const media=active.has(url)?'all':'not all'
    if(link.media!==media)link.media=media
  }
}
