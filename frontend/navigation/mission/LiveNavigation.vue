<script setup>
import Button from '../../shared/ui/Button.vue'
import Badge from '../../shared/ui/Badge.vue'
import Switch from '../../shared/ui/Switch.vue'
import {MapPlus,LocateFixed,Map as MapIcon,CornerUpLeft,House,Activity,Radio,ArrowLeftRight,ShieldCheck,Square} from '@lucide/vue'
import LoadingHint from '../../shared/components/LoadingHint.vue'
import SwitchPrompt from '../../shared/components/SwitchPrompt.vue'
import {computed,inject,ref,shallowRef,onMounted,onBeforeUnmount,watch} from 'vue'
import {useRtc} from '../../communication/webrtc/rtc'
import {sensorRequest} from '../../app/workspace.js'
import {patrolGrid} from '../../app/workspaceRoutes.js'
import {reconcilePoint} from '../patrol/patrol.js'
import {startPatrol} from '../patrol/livePatrol.js'
import ResizeGrip from '../map/ResizeGrip.vue'
import NavigationPanel from '../patrol/NavigationPanel.vue'
import NavigationActions from './NavigationActions.vue'
import NavigationExecution from './NavigationExecution.js'
import LiveExecution from './LiveExecution.vue'
import {mapObservation} from './RobotLocalization.js'
import MotionDiagnostics from './MotionDiagnostics.vue'
import MapName from '../map/MapName.vue'
import NavigationMapPicker from '../map/NavigationMapPicker.vue'
import PatrolMap from '../map/PatrolMap.vue'
const rtc=useRtc()
const selected=ref(-1),snapshot=shallowRef(null)
function editStation(index,patch){
 if(library.value)return library.value.move(index,patch)
 if(locked.value||busy.value||!points.value[index])return
 delete points.value[index].pointId
 Object.assign(points.value[index],patch)
 selected.value=index
}
const patrolMap=ref(null),panel=ref(null)
const library=computed(()=>panel.value?.library)
const containsPoint=xy=>patrolMap.value?.contains(xy)
function selectMarker(i){
 if(library.value)library.value.select(i)
 else selected.value=patrol.value&&selected.value===i?-1:i
}

const bench=inject('bench')
const maps=shallowRef([]),mapId=ref(''),grid=shallowRef(null)
const state=shallowRef({available:false,phase:'offline'}),error=ref(''),busy=ref(false),multi=ref([]),single=ref([]),returnHome=ref(true)
const requested=new URLSearchParams(bench.navigationQuery)
const loops=ref(1),patrol=ref(!requested.has('patrolPoint'))
const binding=computed(()=>{
 const g=grid.value,id=mapId.value
 if(!id||!g||(g.mapFrame??g.frame??'map')!=='map'||!/^[a-f0-9]{64}$/.test(g.version))return null
 return {kind:'grid',id,version:g.version,frame:'map',name:maps.value.find(m=>m.id===id)?.name||id}
})
const points=computed({
 get:()=>patrol.value?multi.value:single.value,
 set:value=>{if(patrol.value)multi.value=value;else single.value=value}
})
const places=computed(()=>points.value.map(p=>({...p,yaw:p.yaw===''?null:p.yaw})))
const waypoints=computed(()=>places.value.map(p=>[p.x,p.y,p.yaw]))
function syncDrafts(previous,current){
 for(const draft of [single.value,multi.value]){
  draft.forEach((point,i)=>{
   draft[i]=reconcilePoint(point,previous,current)
  })
 }
}
function resetSelection(){
 selected.value=patrol.value?-1:points.value.length-1
}
function applyPlaces(selection){
 if(locked.value||busy.value)return
 patrol.value=selection.patrol
 points.value=selection.points.map(p=>({...p}))
 if(selection.patrol)loops.value=selection.loops
 resetSelection()
}
function addPoint(x,y,yaw=null){
 if(library.value)return library.value.pick(x,y,yaw,()=>patrolMap.value?.dismiss())
 if(locked.value||busy.value)return
 if(patrol.value)return panel.value?.startAt(x,y,yaw)
 points.value.splice(0,1,{x,y,yaw})
 selected.value=points.value.length-1
}
const task=computed(()=>{
 const s=state.value
 return s.task?{...s,...s.task,waypoints:s.task.waypoints??s.waypoints}:s
})
const active=computed(()=>['running','starting','canceling','returning'].includes(task.value.phase))
const loading=computed(()=>['uploading','loading','localizing','recovering'].includes(state.value.phase))
const taskPresent=computed(()=>(active.value||['paused','failed','interrupted'].includes(task.value.phase))&&task.value.waypoints?.length>0)
const locked=computed(()=>active.value||taskPresent.value)
const current=computed(()=>mapObservation(state.value,mapId.value,binding.value?.version))
const onboardMap=computed(()=>state.value.desiredMap?.id||state.value.mapId)
const fresh=computed(()=>state.value.connected&&!state.value.stale&&!(state.value.age>=2)&&state.value.phase!=='offline')
const drive=computed(()=>{
 const {drive,age}=state.value
 return fresh.value&&drive&&drive.age+(age??0)<=2?drive:null
})
const showDrive=computed(()=>mapId.value&&(state.value.task||state.value.drive))
const navigationIssue=computed(()=>{
 const {runtime}=state.value
 if(!fresh.value||!mapId.value||mapId.value!==onboardMap.value)return ''
 const loc=runtime?.localization
 if(loc?.error)return '定位异常 · '+loc.error
 if(loc?.mapId&&loc.mapId!==mapId.value&&!loading.value)return '机载地图不一致'
 if(runtime?.phase==='error')return runtime.error||'导航异常'
 if(runtime?.phase==='recovering')return serviceLabels.recovering
 return ''
})
const retry=computed(()=>fresh.value&&state.value.desiredMap?.id&&
  state.value.runtime?.phase==='error'&&mapId.value===onboardMap.value&&!active.value)
const pending=computed(()=>state.value.pending&&state.value.pending!==state.value.ack)
const ready=computed(()=>!busy.value&&!pending.value&&!active.value&&!loading.value&&current.value?.available)
const serviceLabels={ready:'导航可用',recovering:'正在恢复导航',localizing:'导航准备中',error:'导航异常',loading:'正在加载',stopping:'正在卸载',idle:'导航未启用'}
const labels={uploading:'正在传输地图',loading:'正在加载地图',localizing:'正在自动定位',idle:'待巡检',failed:'未完成',stopped:'任务已终止',offline:'机载导航未连接',ready:'待命',running:'巡检中',starting:'正在启动',paused:'任务已暂停',arrived:'已完成',blocked:'未完成',error:'运行异常',canceled:'任务已取消',returning:'返航中',canceling:'正在取消目标'}
const stopCode=computed(()=>drive.value?.stopMatched?drive.value.stopResponse:null)
const stopFailed=computed(()=>stopCode.value!=null&&stopCode.value!==0)
const stopStatus=computed(()=>{
 if(!fresh.value||!state.value.stopRequested)return ''
 if(!drive.value?.stopMatched)return '尚未确认发出'
 if(stopCode.value==null)return '已发出，等待设备回应'
 return stopCode.value===0?'设备已接受':'设备返回错误 '+stopCode.value
})
const driveError=computed(()=>{
 const message=drive.value?.error
 return stopStatus.value&&message==='StopMove response '+stopCode.value?'':message
})
// Body telemetry has its own clock. Expire it even if the next poll stalls.
const bodyExpired=ref(false)
watch(state,({bodyVelocity},_,onCleanup)=>{
 const age=bodyVelocity?.age
 bodyExpired.value=!Number.isFinite(age)||age<0||age>=2
 if(bodyExpired.value)return
 const expiry=setTimeout(()=>{bodyExpired.value=true},(2-age)*1000)
 onCleanup(()=>clearTimeout(expiry))
})
const bodySpeed=computed(()=>{
 const v=state.value.bodyVelocity?.v
 if(bodyExpired.value||!Number.isFinite(v?.[0])||!Number.isFinite(v?.[1]))return null
 return {linear:Math.hypot(v[0],v[1]).toFixed(3),yaw:Number.isFinite(v[2])?v[2].toFixed(3):'—'}
})
const path=computed(()=>current.value?.path||[])
const pose=computed(()=>current.value?.pose)
const phaseLabel=computed(()=>{
 if(!fresh.value)return state.value.connected?'等待机载状态':'未连接'
 if(state.value.cancelling&&['paused','stopped'].includes(task.value.phase))
  return task.value.cancelResult==='accepted'?'等待 Nav2 结束目标':'正在取消目标'
 const phase=locked.value?task.value.phase:state.value.phase
 return phase==='interrupted'?'任务中断':labels[phase]||serviceLabels[phase]||phase
})
function update(next){
 // Preserve only read-only progress when the bridge is unreachable.
 if((!next.connected||next.phase==='offline')&&locked.value){
  const {id,version,kind,phase,mapId,waypoints,completed,total,loops,returnHome,auto_yaw}=task.value
  next.task={id,version,kind,phase,mapId,waypoints,completed,total,loops,returnHome,auto_yaw}
 }
 state.value=next
}
let timer,disposed=false,polling=false,sequence=0,command=0
async function refresh(follow=false){
 if(disposed||polling)return
 polling=true
 const ticket=sequence
 try{
  const after=follow?'?after='+encodeURIComponent(state.value.completeViewId||''):''
  const next=await sensorRequest('/api/navigation/state'+after,undefined,5000)
  if(ticket!==sequence)return
  const prev=state.value
  // A pulled cloud can arrive between two reports. Reuse the unchanged grid and pose.
  if(next.cloudPull&&next.viewId&&next.viewId===prev.viewId&&next.epoch===prev.epoch&&
     next.runtimeId===prev.runtimeId&&next.mapId===prev.mapId&&next.pose&&prev.pose&&next.localView&&prev.localView){
   next.pose=prev.pose
   next.path=prev.path
   for(const name of ['grid','cylinders','trajectory'])next.localView[name]=prev.localView[name]
  }
  update(next)
 }catch(e){if(ticket===sequence)update({available:false,phase:'offline',note:e.message})}finally{polling=false}
}
const listing=ref(true)
const mapDialog=ref(null),browsing=ref(false)
const mapName=computed(()=>maps.value.find(m=>m.id===mapId.value)?.name||mapId.value||'选择地图')
const switchPrompt=ref(null)
const switchLocked=computed(()=>locked.value||loading.value||busy.value)
async function previewMap(id){
 if(switchLocked.value||id===mapId.value)return
 const from=mapId.value
 if(single.value.length||multi.value.length||library.value?.editing||panel.value?.editingRoute){
  const accepted=await switchPrompt.value?.ask({
   title:'切换到「'+(maps.value.find(m=>m.id===id)?.name||id)+'」？',
   effects:'当前地图的单点目标、巡检草稿和未保存的点位或路线编辑将被清空。',
   action:'放弃并切换'
  })
  if(!accepted||switchLocked.value||from!==mapId.value)return
 }
 mapDialog.value?.close()
 mapId.value=id
}
function openPicker(){
 browsing.value=true
 mapDialog.value.showModal()
}
const lastMapKey='as2.navigation.lastPreview'
async function mapList(initialState){
 listing.value=true
 error.value=''
 try{
  const [list]=await Promise.all([sensorRequest('/sensors/maps/list'),initialState])
  if(disposed)return
  maps.value=list.filter(patrolGrid)
  const id=requested.get('mapId')
  if(disposed||mapId.value)return
  if(id&&!maps.value.some(m=>m.id===id)){
   error.value='所选地图不可用，请重新选择。'
   return
  }
  let preferred=onboardMap.value
  if(!state.value.connected){
   try{preferred=localStorage.getItem(lastMapKey)}catch{preferred=null}
  }
  mapId.value=id||maps.value.find(m=>m.id===preferred)?.id||''
 }catch(e){error.value=e.message}finally{listing.value=false}
}
watch(mapId,async (id,_,onCleanup)=>{
 let stale=false
 onCleanup(()=>{stale=true})
 selected.value=-1;multi.value=[];single.value=[];loops.value=1;grid.value=null;error.value=''
 if(!id)return
 try{
  const item=await sensorRequest('/sensors/maps/grid?id='+encodeURIComponent(id))
  if(stale)return
  grid.value=item
  try{localStorage.setItem(lastMapKey,id)}catch{/* Storage may be disabled. */}
 }catch(e){if(!stale)error.value=e.message}
})
watch([()=>state.value.epoch,onboardMap,()=>task.value.mapId,taskPresent],()=>{
 if(taskPresent.value&&task.value.mapId)mapId.value=task.value.mapId
 else if(!mapId.value&&onboardMap.value&&maps.value.some(m=>m.id===onboardMap.value))mapId.value=onboardMap.value
})

async function send(op){
 if(disposed||busy.value&&op!=='stop')return
 if(op==='load_map'&&(locked.value||!mapId.value||mapId.value==='walk'))return
 const submitted=op==='start'?panel.value?.capture():null
 const ticket=++command
 busy.value=true;error.value=''
 try{
  let body={op}
  if(['return','load_map','relocalize','retry_navigation','unload_map'].includes(op))body.mapId=mapId.value
  if(op==='start')body=startPatrol(mapId.value,waypoints.value,patrol.value?loops.value:1,{returnHome:returnHome.value,pose:pose.value})
  const reply=await sensorRequest('/api/navigation/control',{...body,tab:rtc.tab})
  if(disposed||ticket!==command)return
  if(op!=='load_map'&&reply.error&&(!reply.pending||reply.pending===reply.ack))throw Error(reply.error)
  sequence++
  if(submitted)snapshot.value=submitted
  update(reply)
  await refresh()
 }catch(e){if(ticket===command)error.value=e.message}finally{if(ticket===command)busy.value=false}
}
async function poll(){
 if(disposed)return
 const follow=state.value.connected&&typeof state.value.completeViewId==='string'&&!document.hidden
 await refresh(follow)
 if(!disposed)timer=setTimeout(poll,follow&&!polling&&!busy.value&&state.value.viewId?0:500)
}
onMounted(async()=>{
 await mapList(refresh())
 if(!disposed)timer=setTimeout(poll,500)
})
onMounted(()=>{
 bench.navigationSource={
  get state(){return state.value},
  get maps(){return maps.value},
  get map(){return mapId.value},
  get showingSpeed(){return locked.value||!!stopStatus.value},
  get locked(){return switchLocked.value},
  select:previewMap
 }
})
onBeforeUnmount(()=>{bench.navigationSource=null;disposed=true;sequence++;clearTimeout(timer)})
</script>

<template>
 <section class="live-navigation navigationBoard" aria-label="真机导航巡检">
  <SwitchPrompt v-if="!switchLocked" ref="switchPrompt"/>
  <div class="map-view" :class="{blank:!mapId}">
  <dialog ref="mapDialog" class="map-dialog" aria-label="选择地图" @close="browsing=false" @click.self="mapDialog.close()">
    <NavigationMapPicker v-if="browsing" :maps="maps" :pending="listing" :selected="mapId"
      :onboard="state.connected?state.mapId:''" :locked="locked" :busy="busy||loading"
      @close="mapDialog.close()" @select="previewMap" @saved="maps=[$event,...maps]">
      <template #actions>
        <Button v-if="state.connected&&(locked||busy||loading||pending||state.cancelling)" variant="destructive"
                @click="mapDialog.close();send('stop')"><Square fill="currentColor"/>停止</Button>
      </template>
    </NavigationMapPicker>
  </dialog>
   <div v-if="mapId" class="map-bar">
  <span class="map-name"><MapIcon/><MapName :name="mapName"/></span>
  <Badge v-if="grid&&(!state.connected||!current)" class="preview-tag"
    :title="state.connected?'当前地图与机载地图不一致':'仅在本机预览'">{{state.connected?'未加载到机器人':'本地'}}</Badge>
  <Button variant="outline" class="map-select" aria-haspopup="dialog" :aria-expanded="browsing"
    :aria-label="'巡检地图，'+mapName+'，切换地图'" @click="openPicker">
    <ArrowLeftRight/>切换地图
  </Button>
  <div class="map-tools">
  <Button size="sm" variant="outline" v-if="state.connected" :disabled="busy||locked||loading||!current||!fresh||!state.mapId||state.cancelling"
    title="保留当前地图和里程计，重新搜索全图并清除旧返航点" @click="send('relocalize')"><LocateFixed/>全局重定位</Button>
  </div>
   </div>
   <PatrolMap :batch="panel?.batch" ref="patrolMap" v-if="grid" :grid="grid" :state="current" :pose="pose" :path="path" :locked="locked||busy||panel?.browsingRoutes||panel?.saving"
     :preview-ortho="requested.get('layer')==='ortho'&&requested.get('mapId')===mapId"
     :cloud-map="maps.find(m=>m.id===mapId&&(m.hasCloud||m.staticPoints))"
     :route-preview="panel?.routePreview" :picking="panel?.picking" :library="!!library&&!panel?.editingRoute" :readonly="panel?.readOnlyRoute" :route="library?.markers??waypoints" :task="taskPresent&&task.mapId===mapId?task:null" @pick="addPoint" :selected="library?library.selected:selected"
     @select="selectMarker" @edit="editStation"/>
   <div v-else class="empty">
    <span v-if="error" role="alert">{{error}}</span>
    <LoadingHint v-else-if="mapId||listing"><span role="status">正在加载地图…</span></LoadingHint>
    <Button v-if="!mapId&&!listing&&maps.length" aria-haspopup="dialog" @click="openPicker"><MapIcon/>选择地图</Button>
    <Button v-else-if="!mapId&&!listing&&error" variant="outline" @click="mapList()">重试</Button>
    <Button v-else-if="!mapId&&!listing" as="a" :href="bench.links.collect"><MapPlus/>采集建图</Button>
   </div>
  </div>
  <ResizeGrip/>
  <NavigationPanel ref="panel" :contains="containsPoint" @pick="patrolMap?.startPick()" onboard v-model:selected="selected" :unavailable="!mapId" :binding="binding" :points="places" :patrol="patrol"
                   v-model:loops="loops" :locked="busy||locked" :executing="locked"
                   @orient="patrolMap?.orient()" @mode="patrol=$event;resetSelection()" @apply="applyPlaces" @catalog-change="syncDrafts" @change="points=$event"
                   @edit="(i,key,value)=>editStation(i,{[key]:value})">
   <template #more>
    <Button variant="ghost" size="sm" v-if="fresh&&state.desiredMap?.id===mapId" :disabled="busy||pending||state.cancelling||state.phase==='uploading'" @click="send('unload_map')">卸载机载地图</Button>
   </template>
   <template #status>
    <span v-if="showDrive&&drive?.enabled&&drive.matched" class="authorized" role="img" aria-label="导航已授权" title="导航已授权"><ShieldCheck :size="18"/></span>
    <Badge v-if="state.connected||locked" class="mission-phase" :class="{
      connected:fresh,
      problem:fresh&&(state.cancelling||['error','recovering'].includes(state.runtime?.phase)),
      failed:fresh&&(task.cancelResult==='rejected'||stopFailed)
    }">{{phaseLabel}}</Badge>
   </template>
   <template #editor>
    <p v-if="mapId==='walk'" class="note">请选择导航地图</p>
    <span v-if="places.some(p=>p.action&&p.action!=='arrive')" class="note" role="status">真机不执行停留和快照动作</span>
   </template>
   <template #liveExecution>
    <LiveExecution :state="task" :snapshot="snapshot"/>
   </template>
   <template #details>
    <label v-if="!locked&&mapId" class="return"><CornerUpLeft/>结束后返回起点<Switch v-model="returnHome" aria-label="结束后返回起点" :disabled="busy"/></label>
    <NavigationExecution v-if="!locked&&current" :state="task"/>
    <MotionDiagnostics v-if="locked" :state="state" :show-body="!stopStatus" compact @inspect="bench.diagnosticTab='motion'"/>
   </template>
   <template #actions>
    <p v-if="showDrive&&(!drive?.enabled||!drive.matched)" role="alert">{{!drive?'导航授权未知':!drive.enabled?'导航未授权':'导航授权不匹配'}}</p>
    <p v-if="navigationIssue&&navigationIssue!==state.note&&navigationIssue!==phaseLabel" role="alert">{{navigationIssue}}</p>
    <p v-if="state.note&&(state.connected||state.note!=='请先连接 AS2')" class="note" role="status">{{state.note}}</p>
  <p v-if="pending" role="status" class="note">等待机载确认</p>
  <p v-if="state.checkpointError" role="alert">进度保存失败 · {{state.checkpointError}}</p>
  <p v-if="state.uploadError" role="alert">地图传输失败 · {{state.uploadError}}</p>
  <p v-if="task.cancelResult==='rejected'" role="alert">Nav2 未确认取消原目标 <Button size="xs" variant="ghost" @click="bench.diagnosticTab='navigation'">查看诊断</Button></p>
  <p v-if="task.review&&taskPresent" class="note">请核对当前站点是否已到达，继续将重新执行该站。</p>
  <p v-if="task.phase==='interrupted'&&ready" class="note">导航已恢复，等待手动继续。</p>
  <p v-else-if="taskPresent&&task.error&&task.error!==state.note" class="note">{{task.error}} <Button size="xs" variant="ghost" @click="bench.diagnosticTab='navigation'">查看诊断</Button></p>
  <p v-if="driveError" role="alert">{{driveError}} <Button size="xs" variant="ghost" @click="bench.diagnosticTab='motion'">查看诊断</Button></p>
  <p v-if="error" role="alert">{{error}}</p>
    <div v-if="stopStatus" class="stop-feedback">
      <span><Radio/>停止指令</span>
      <span class="receipt" :role="stopFailed?'alert':'status'" :class="{accepted:stopCode===0}">{{stopStatus}}</span>
      <span><Activity/>机身实测</span>
      <span v-if="bodySpeed" class="speed">{{bodySpeed.linear}} m/s · {{bodySpeed.yaw}} rad/s</span>
      <span v-else>暂无实时数据</span>
    </div>
    <template v-if="state.connected">
      <NavigationActions v-if="retry" label="重试恢复" :disabled="busy||pending" stop-label="停止" @submit="send('retry_navigation')" @stop="send('stop')"/>
      <NavigationActions v-else-if="!locked&&!current" :label="loading?phaseLabel:'加载地图并定位'"
        :disabled="busy||loading||!grid||!mapId||mapId==='walk'" stop-label="停止" @submit="send('load_map')" @stop="send('stop')"/>
      <NavigationActions v-else icons :label="active?'暂停':taskPresent?'继续':patrol?'开始巡检':'开始导航'" :pausing="active"
        :disabled="active?busy:!ready||state.cancelling||(!taskPresent&&!points.length)"
        stop-label="停止"
        @submit="send(active?'pause':taskPresent?'resume':'start')" @stop="send('stop')">
        <Button size="sm" variant="outline" :disabled="!ready||state.cancelling||state.home===null" @click="send('return')"><House/>返航</Button>
      </NavigationActions>
    </template>
   </template>
  </NavigationPanel>
 </section>
</template>
<style scoped>
.live-navigation{height:calc(100dvh - var(--bench-top));margin:calc(-1 * var(--pad));background:white;font-size:13px}
.map-view{display:grid;min-height:0;min-width:0;container-type:inline-size}
.map-view{grid-template-rows:auto minmax(0,1fr)}
.map-bar,.map-bar label,.return{display:flex;align-items:center;gap:9px}
.map-bar{padding:10px 14px;border-bottom:1px solid var(--edge);flex-wrap:nowrap}
.map-name{display:flex;align-items:center;gap:8px;min-width:0;font-size:15px;font-weight:600}
.map-name svg{width:18px;flex:none;color:var(--muted)}
.map-bar .map-select{height:34px;gap:7px;padding:0 12px;cursor:pointer;font-size:14px}
.live-navigation .map-bar button.map-select[aria-haspopup]:is(:hover,[aria-expanded=true],:focus-visible){background:var(--tint);border-color:var(--accent)}
.map-select:active{transform:translateY(1px)}
.map-dialog{width:min(72rem,94vw);max-height:90dvh;margin:auto;padding:0;border:1px solid var(--edge);border-radius:16px;background:var(--surface);color:var(--ink);box-shadow:0 24px 80px #03091680,0 4px 16px #03091640}
.map-dialog::backdrop{background:#040911a6;backdrop-filter:blur(4px)}
.map-tools{display:flex;gap:8px;margin-left:auto}
.map-tools:empty{display:none}
.return{cursor:pointer}
.return>svg,.stop-feedback svg{width:15px;height:15px;color:var(--muted)}
.return>svg{flex:none}
.return :deep([role=switch]){margin-left:auto}
@container (max-width:500px){
 .map-bar{gap:6px;padding:8px}
 .map-tools{margin-left:0}
 .preview-tag{font-size:12px}
}
.map-bar .preview-tag{flex:none;white-space:nowrap;padding:3px 8px;border-radius:6px;background:var(--field)}
.live-navigation button:disabled{opacity:.55;cursor:default}
.live-navigation .map-bar button:enabled:hover{border-color:var(--accent);background:var(--tint)}
.map-view.blank{grid-template-rows:minmax(0,1fr)}
.empty{display:grid;place-content:center;justify-items:center;gap:12px;background:var(--surface)}
.authorized{display:inline-flex;color:var(--positive)}
.live-navigation .mission-phase[data-slot]{background:color-mix(in srgb,currentColor 9%,transparent);border:0;color:var(--phase-color,var(--muted));border-radius:20px}
.mission-phase.connected{--phase-color:var(--positive)}
.mission-phase.problem{--phase-color:var(--warning,#925300)}
.mission-phase.failed{--phase-color:var(--danger)}
.mission-phase:before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor}
.stop-feedback{display:grid;grid-template-columns:auto 1fr;gap:7px 8px;font-size:12px;color:var(--muted);line-height:18px;padding:10px 12px;border-radius:9px;background:var(--surface);border:1px solid var(--edge)}
.stop-feedback>:nth-child(odd){display:flex;align-items:center;gap:7px}
.stop-feedback>:nth-child(even){text-align:right;margin:0}
.stop-feedback .receipt{font-weight:600;color:var(--warning,#925300)}
.stop-feedback .accepted{color:var(--positive)}
.stop-feedback [role=alert]{color:var(--danger)}
.stop-feedback .speed{color:var(--ink);font-variant-numeric:tabular-nums}
.live-navigation :deep(.navPanelTitle){border-bottom:1px solid var(--edge);padding:11px 0}
.live-navigation :deep(.navigationPanel .taskModes){background:var(--surface);padding:4px;border:1px solid var(--edge)}
.live-navigation :deep(.navigationPanel .taskModes button[aria-pressed=true]){background:var(--tint);color:var(--accent)}
.live-navigation :deep(.navigationPanel #patrolList){--row:clamp(44px,6dvh,54px)}
.live-navigation :deep(.navigationPanel .navCommands button){height:40px;font-weight:550}
.live-navigation :deep(.activeTask .navExecutionControls){margin-top:0}
.live-navigation :deep(.navigationPanel .navCommands #go){flex:1.45}
.live-navigation :deep(.navigationPanel .navCommands #cancel){color:var(--danger);border-color:color-mix(in srgb,var(--danger) 35%,transparent);background:color-mix(in srgb,var(--danger) 9%,transparent)}
.live-navigation :deep(.navigationPanel .navCommands #cancel:hover){background:color-mix(in srgb,var(--danger) 18%,transparent)}
@media(max-width:820px){
 .live-navigation{height:auto;grid-template-rows:55dvh auto}
}
.note,[role=alert]{font-size:12px;color:#607087;margin:4px 0}
[role=alert]{color:#ae2831}
.preview-tag{font-size:12px;color:var(--muted)}
</style>
