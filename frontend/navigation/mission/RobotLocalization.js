import {h} from 'vue'

export function mapObservation(state,mapId,version){
  if(!mapId||(state.mapId||state.desiredMap?.id)!==mapId||
     (state.mapFrame??state.frame??'map')!=='map'||state.mapVersion&&state.mapVersion!==version)return null
  if(!state.connected||state.stale||state.age>=2||['loading','uploading','offline'].includes(state.phase))
    return {...state,available:false,pose:null,path:[],runtime:null}
  if(state.mapId)return state
  // A planner outage can remove the active map while localization is still valid.
  const loc=state.runtime?.localization
  const valid=loc?.mapId===mapId&&loc.localized&&!loc.error&&Array.isArray(loc.pose)&&
    loc.pose.length===3&&loc.pose.every(Number.isFinite)
  return {...state,available:false,pose:valid?loc.pose:null,path:[],localView:null}
}

// The active map ID is unset during the initial match. Use the locator's own ID.
export default function RobotLocalization({state,mapId}) {
  const runtime=state.runtime
  const loc=runtime?.localization
  const row=(status,items=[],tracking=false)=>{
    const label=h('b',{class:{tracking}},status)
    return h('div',{class:'robotLocation','aria-label':'真机定位'},items.length?[
      h('details',[
        h('summary',{title:'定位详情'},label),
        h('div',items.map(text=>h('em',text)))
      ])
    ]:label)
  }
  if(!state.connected||state.phase==='offline')return row('未连接')
  if(state.stale||state.age>=2)return row('机载快照过期')
  if(['loading','uploading'].includes(state.phase))return row('正在加载地图')
  if(!loc?.mapId)return row('等待定位')
  if(loc.mapId!==mapId||state.mapId&&state.mapId!==mapId)return row('机载地图不一致')
  const odom=loc.odometry==='robot_pose'?'宇树 robot_pose':loc.odometry==='fastlio'?'FAST-LIO2':loc.odometry
  const source=[odom||'未上报',runtime.odometryFilter].filter(Boolean).join(' + ')
  const items=['里程计 '+source,'地图匹配 '+(loc.tracking||'未上报')]
  const frames=loc.globalMatch?.frames
  if(Number.isInteger(frames)&&frames>0)items.push('上次全局匹配 '+(loc.globalMatch.search?loc.globalMatch.search+' · ':'')+frames+' 帧')
  if(Number.isFinite(loc.score))items.push('匹配分 '+loc.score.toFixed(3))
  if(loc.error)return row('定位异常 · '+loc.error,items)
  const tracking=loc.localized===true&&(state.mapId===mapId||state.desiredMap?.id===mapId)
  return row(tracking?'定位跟踪中':'定位中',items,tracking)
}
RobotLocalization.props=['state','mapId']
