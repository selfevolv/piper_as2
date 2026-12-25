import {originOf,sourceLabel} from './archive.js'

export const stamp=d=>new Date(d).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'}).replaceAll('/','-')
export function bytes(n){
  if(!Number.isFinite(n))return '—'
  const i=Math.min(4,Math.floor(Math.log2(Math.max(1,n))/10))
  return Number((n/1024**i).toFixed(i>=3?2:1))+' '+['B','KiB','MiB','GiB','TiB'][i]
}
export const types={all:'全部资源',bag:'原始数据',map:'地图与点云',patrol:'巡检资源',sim:'运行记录'}
export const glyph={bag:'scan',map:'map',sim:'lab',point:'grid',route:'trail',result:'pulse',activity:'clock'}
const modes={pcd:'机载点云',onboard:'机载录制',offline:'历史录包地图',live:'历史地图',reference:'参考地图',import:'导入地图',slam:'场景建图',manual:'遥操作',auto:'自主导航',mujoco:'MuJoCo',grid:'平面预演',mixed:'混合实验',mapping:'建图'}
const states={completed:'已完成',arrived:'已到达',interrupted:'已中断',cancelled:'已取消',failed:'失败',blocked:'受阻',paused:'已暂停'}
export const columns={
  all:['类型','场景','文件大小','创建时间'],bag:['场景','录制时长','话题数量','文件大小','创建时间'],
  map:['场景','建图方式','分辨率','创建时间'],sim:['类型','场景','时长','创建时间'],
  patrol:['类型','场景','地图版本','创建时间'],trash:['类型','场景','文件大小','删除时间']
}
export const patrolRow=r=>['point','route','result'].includes(r.type)
export const group=r=>patrolRow(r)?'patrol':r.type==='activity'?'activity':r.mode==='slam'?'slam':'file'
export const canClassify=r=>['activity','file'].includes(group(r))&&(!r.sceneLocked||!r.originLocked)
export const rawSim=r=>r.type==='sim'&&r.hasLidar&&['manual','auto','mixed'].includes(r.mode)
export function category(r,tab){
  switch(tab){
    case 'all':return true
    case 'bag':return r.type==='bag'||rawSim(r)
    case 'map':return r.type==='map'
    case 'patrol':return r.type==='point'||r.type==='route'
    case 'sim':return ['activity','result','sim'].includes(r.type)
    default:return false
  }
}
export function kind(r){
  if(r.type==='map')return r.hasGrid===false?'独立点云':r.hasCloud?'栅格与点云':'二维栅格'
  if(r.type==='result')return r.routeId||r.total>1?'多点巡检':'单点导航'
  if(r.type==='activity')return modes[r.mode]||'运行摘要'
  if(r.type==='sim')return (modes[r.mode]||'仿真')+'录制'
  return {bag:'采集录包',point:'巡检点',route:'巡检路线'}[r.type]
}
const metric=(n,unit='',digits=2)=>Number.isFinite(n)?+n.toFixed(digits)+unit:undefined
export function fields(r){
  const duration=r.seconds==null?'—':metric(r.seconds,' s')
  return {类型:kind(r),文件大小:bytes(r.size),创建时间:r.created?stamp(r.created):'—',删除时间:r.deleted?stamp(r.deleted):'—',
    录制时长:duration,时长:duration,话题数量:r.topics,消息数量:r.count?.toLocaleString(),
    建图方式:modes[r.mode],分辨率:r.resolution?+(r.resolution*100).toFixed(3)+' cm':'—',地图尺寸:r.dimensions,
    实验类型:modes[r.mode],场景:r.scene||'未归属',地图版本:r.version?.slice(0,10),来源录包:r.source,帧数:r.frames,格式:r.format}
}
export function details(r){
  const f=fields(r)
  const keys={bag:['录制时长','消息数量','话题数量'],map:['建图方式','分辨率','地图尺寸'],sim:['实验类型','录制时长','帧数']}[r.type]||[]
  const extra={},metrics={}
  if(r.type==='point')Object.assign(extra,{'X / Y':r.x.toFixed(2)+' / '+r.y.toFixed(2)+' m',朝向:r.yaw==null?'自动':r.yaw+'°'})
  if(r.type==='route')Object.assign(extra,{巡检路线:r.stops.length+' 站 · '+r.loops+' 圈'})
  if(r.type==='activity'||r.type==='result'){
    Object.assign(metrics,{用时:metric(r.seconds,' s'),行程:metric(r.travel,' m'),峰值速度:metric(r.speedMax,' m/s'),
      最大定位标准差:metric(r.uncertaintyMax,' m',3),碰撞接触步数:metric(r.contacts)})
    Object.assign(extra,{状态:states[r.status]||r.status,就近停靠:r.nearby?.length?r.nearby.length+' 次':undefined,
      进度:r.total!=null?r.completed+' / '+r.total+' 站':undefined,...metrics,轨迹采样:r.samples??r.track?.length,帧数:r.frames,点数:r.points})
  }
  const values={类型:f.类型,场景:f.场景,来源:sourceLabel(r),来源依据:r.originNote,创建时间:f.创建时间,
    ...Object.fromEntries(keys.map(k=>[k,f[k]])),...extra,格式:f.格式,文件大小:r.size!=null?f.文件大小:null,
    建图算法:r.algorithm,版本号:r.revision?('v'+r.revision):null,坐标系:r.frame,地图版本:f.地图版本,场景版本:r.sceneVersion?.slice(0,10)}
  return {
    fields:Object.fromEntries(Object.entries(values).filter(([,v])=>v!=null&&v!=='')),
    missing:Object.keys(metrics).filter(k=>metrics[k]===undefined)
  }
}

// A coordinate match is insufficient. Grid assets require their original ID, frame and file digest.
function matches(r,b){
  return b?.frame==='map'&&r.frame==='map'&&/^[a-f0-9]{64}$/.test(r.version)&&b.version===r.version&&
    (b.kind==='scene'?r.mode==='slam'&&b.id===r.sceneId:b.kind==='grid'&&b.id===r.id)
}
export function catalogRows(files,patrol,activities,sceneMaps){
  const maps=[...files.filter(r=>r.type==='map'),...sceneMaps]
  const rows=[...files,...sceneMaps,...activities].map(r=>({...r}))
  const byId=new Map(rows.map(r=>[r.id,r]))
  function connect(row,other){
    if(!other||row===other)return
    for(const [a,b] of [[row,other],[other,row]]){
      a.related??=[]
      if(!a.related.includes(b.id))a.related.push(b.id)
    }
  }
  for(const [type,items] of [['point',patrol.points],['route',patrol.routes],['result',patrol.results]]){
    for(const item of items||[]){
      const b=item.binding,scene=b.kind==='scene'
      const map=maps.find(r=>matches(r,b))
      const row={...item,type,version:b.version,frame:b.frame,seconds:item.duration,
        sceneId:scene?b.id:map?.sceneId,scene:scene?b.name:map?.scene,sceneVersion:map?.sceneVersion,
        origin:item.environment==='sim'||scene?'sim':map?.origin||'unknown',
        originNote:scene?'绑定仿真场景地图':item.environment==='sim'?'本地栅格仿真':map?'绑定地图 · '+sourceLabel(map):'无匹配的地图版本',
        created:item.created??item.updated,missingMap:!map||!!map.deleted,sceneLocked:true,originLocked:true}
      rows.push(row)
      byId.set(row.id,row)
      connect(row,byId.get(map?.id))
    }
  }
  for(const row of rows){
    const source=byId.get(row.source)
    if(source&&['bag','sim'].includes(source.type)){
      connect(row,source)
      if(!row.sceneId&&source.sceneId){
        row.sceneId=source.sceneId
        row.scene=source.scene
      }
    }
    if(row.type==='map'){
      const cloud=byId.get(row.pcd)
      if(cloud?.mode==='pcd')connect(row,cloud)
      const parent=byId.get(row.parent)
      if(parent?.type==='map')connect(row,parent)
    }
    if(row.type==='activity'||row.type==='sim'){
      const version=row.version||row.mapId
      const target=row.type==='activity'?row.mapId:row.source
      const candidates=maps.filter(m=>m.frame==='map'&&m.version&&(!row.sceneId||row.sceneId===m.sceneId)&&
        (target&&target===m.id?(!row.version||m.version===row.version):version===m.version))
      const map=target?candidates.find(m=>m.id===target):!row.sourceMapId&&candidates.length===1?candidates[0]:null
      if(map){
        connect(row,byId.get(map.id))
        row.version=map.version
        row.frame=map.frame
        if(map.sceneId&&!row.sceneId){row.sceneId=map.sceneId;row.scene=map.scene}
      }
      if(row.type==='activity'&&originOf(row)==='unknown'){
        const evidence=source||map
        if(evidence&&originOf(evidence)!=='unknown'){
          row.origin=evidence.origin
          row.originNote='关联原件 · '+evidence.name
        }
      }
    }
    if(row.type==='result')connect(row,byId.get(row.routeId))
    if(row.type==='route')for(const stop of row.stops)if(stop.pointId)connect(row,byId.get(stop.pointId))
  }
  return rows
}
export function filtered(rows,{scene='all',origin='all',time='all',query='',trash=false,sort='recent'},now=Date.now()){
  const q=query.trim().replaceAll('/','-').toLowerCase()
  const date=r=>(trash?r.deleted:r.created)||0
  const start=time==='today'?Math.floor((now+28800000)/86400000)*86400000-28800000:
    time==='all'||time==='unknown'?0:now-Number(time)*86400000
  return rows.filter(r=>!!r.deleted===trash&&(trash||
    ((origin==='all'||originOf(r)===origin)&&(scene==='all'||(r.sceneId||'@none')===scene)&&
    (time==='all'||(time==='unknown'?!date(r):!!date(r)&&date(r)>=start))))&&
    (!q||[r.name,r.id,r.scene,kind(r),r.version,r.algorithm,sourceLabel(r),date(r)&&stamp(date(r))].join(' ').toLowerCase().includes(q)))
    .sort((a,b)=>sort==='name'?a.name.localeCompare(b.name,'zh-CN'):sort==='size'?(b.size||0)-(a.size||0):
      sort==='duration'?(b.seconds||0)-(a.seconds||0):sort==='oldest'?(date(a)||Infinity)-(date(b)||Infinity):date(b)-date(a))
}
