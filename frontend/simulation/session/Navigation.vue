<script setup>
import Button from '../../shared/ui/Button.vue'
import Switch from '../../shared/ui/Switch.vue'
import {Layers,Ellipsis,Play} from '@lucide/vue'
import LoadingHint from '../../shared/components/LoadingHint.vue'
import NearbyStops from '../../navigation/patrol/NearbyStops.vue'
import NavigationDiagnostics from '../evaluation/NavigationDiagnostics.vue'
import NavigationMap from '../scenes/NavigationMap.vue'
import ViewDeck from '../../shared/components/ViewDeck.vue'
import ResizeGrip from '../../navigation/map/ResizeGrip.vue'
import NavigationPanel from '../../navigation/patrol/NavigationPanel.vue'
import NavigationActions from '../../navigation/mission/NavigationActions.vue'
import RouteOverlay from '../../navigation/map/RouteOverlay.vue'
import MapTools from '../../navigation/map/MapTools.vue'
import NavigationExecution from '../../navigation/mission/NavigationExecution.js'
import {matchesExecution} from '../../navigation/mission/executionSnapshot.js'
import {routeProgress} from '../../navigation/patrol/patrol.js'
import {missionHistory} from '../../navigation/mission/missionHistory.js'
import {simulationActivity} from '../../data/replay/activities.js'
import {saveResult} from '../../navigation/patrol/patrolStore.js'
import SimulationRecorder from '../evaluation/SimulationRecorder.vue'
import SceneCapture from '../scenes/SceneCapture.vue'
import SimulationTabs from './SimulationTabs.vue'
import SwitchPrompt from '../../shared/components/SwitchPrompt.vue'
import {switchPlan,switchReady} from './simulationSwitch.js'
import SceneChoice from '../scenes/SceneChoice.vue'
import MotionPad from '../../control/input/MotionPad.vue'
import {computed, inject, nextTick, ref, shallowReactive, watch, onMounted, onBeforeUnmount, useTemplateRef} from 'vue'
import {useRoute} from 'vue-router'
import {useNavigationTelemetry,formatReading as n} from '../evaluation/useNavigationTelemetry.js'
import {deg,fromPlace,singleGoal,useSimulationDraft} from './useSimulationDraft.js'
import {useSimulationPlayback} from '../evaluation/useSimulationPlayback.js'
import {sample} from '../../shared/renderers/gait.js'
import {useTeleop} from '../../control/input/useTeleop.js'
import {settled} from '../../control/input/motion.js'
import {manualSurvey,simulationControlConfig,useSimulationControl,useSimulationModes} from './useSimulationControl.js'
import {useSticks} from '../../control/input/useSticks.js'
import {chart} from '../../shared/renderers/map.js'
import {arena,gridResolution,laserHit,sceneCatalog,sceneFor,sceneTargets} from '../scenes/scenes.js'

const {standalone=false}=defineProps({standalone:Boolean})
const route=standalone?null:useRoute()
const config=inject('config',{})
const bench=inject('bench',{})
const draft=bench.simulationDraft
const routeTask=()=>route?.hash==='#capture'?'capture':
  standalone||route.path==='/lab'||route.hash==='#nav'?'nav':'operate'
const dashboard=standalone?'http://127.0.0.1:8765':''
const records=dashboard+'/sensors/?replay=latest&env=sim#'
const recorder=useTemplateRef('recorder')
const utilities=ref()
const layerMenu=ref()
const fullRecording=ref(false)
const mapCanvas=useTemplateRef('mapCanvas')
const sceneHost=useTemplateRef('sceneHost')
const feedbackButton=useTemplateRef('feedbackButton')
const selectedStation=ref(-1),markers=ref([])
const placement=ref(null)
const options=shallowReactive({laserHit,markers:(points,preview)=>{markers.value=points;placement.value=preview},showLocations:false,showGlobal:false,showPlan:true,showPrediction:true,showCandidates:false,showStop:false,showLocal:false,showTrail:true,showLaser:true,showTerrain:false,
  showModel:false,navCloud:false,captureCloud:true,showHistory:true,showRobot:true,followMap:false})
function panels(ui,signal){
  document.addEventListener('pointerdown',e=>{
    if(!e.target.closest('#feedback,#showFeedback'))ui.feedback=false
  },{signal})
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape')ui.feedback=false
  },{signal})
}
const phases={unmapped:'无图待命',manual:'遥操作',offline:'待启动',boot:'启动中',mapping:'建图中',localizing:'定位中',ready:'待命',planning:'规划中',
  preview:'已规划',starting:'启动跟踪',running:'导航中',braking:'制动中',arrived:'已到达',blocked:'未通过',
  paused:'已暂停',stopping:'关闭中',error:'运行异常'}
// Frames and clips contain large grids. Observe replacement, never proxy their samples.
const session=shallowReactive({
  live:{},shown:{},pending:null,request:null,failed:false,restarting:false,notice:'',
  get busy(){return !!this.request}
})
const scenes=shallowReactive({items:[arena],target:null,stopping:false,error:''})
const switching=computed(()=>scenes.stopping||!!scenes.target)
const {edit,targets:editTargets,total,places,syncDrafts,reset:resetDraft,select,restoreTask,matchesTask,planTarget}=
  useSimulationDraft(sceneTargets(arena),draft?.edit)
const ui=shallowReactive({task:routeTask(),scene:arena,sceneNotice:'',sceneError:false,options,
  tool:'pick',cursor:'map · m',lens:draft?.lens??'follow',
  space:true,world:null,modelHint:'',feedback:false})
const navigation=computed(()=>ui.task==='nav')
const visibleViews=ref(['map','scene'])
const simViews=computed(()=>{
  const scene={id:'scene',label:'三维场景'},map={id:'map',label:'二维地图'}
  return navigation.value?[map,scene]:[scene,map]
})
const floating=computed(()=>ui.task!=='operate')
const captureSection=ref('实时建图')
const capture=computed(()=>ui.task==='capture')
const cloudView=computed({
  get:()=>capture.value?options.captureCloud:options.navCloud,
  set:value=>{options[capture.value?'captureCloud':'navCloud']=value}
})
const xy=p=>'X '+n(p[0])+'　Y '+n(p[1])+' m'
let lastMap=draft?.mapVersion
let watchToken=null,polling=false,generation=0
const lifetime=new AbortController()
const {signal}=lifetime
panels(ui,signal)
let mapper
const inflight=computed(()=>['boot','mapping','localizing','planning','starting','braking','stopping'].includes(session.live.phase))
const live=computed(()=>session.live)
const awaitingFrame=computed(()=>!live.value.phase&&!session.failed)
const experimental=computed(()=>live.value.navProfile==='experimental')
const mine=computed(()=>ui.scene.id!==arena.id)
const playback=useSimulationPlayback(session,{signal,capture,mine,onStart(){
  options.showTerrain=false
  access.release()
  session.notice=''
}})
const {remember,leave,seek}=playback
const recordable=computed(()=>!session.restarting&&live.value.active&&!session.failed&&!playback.replaying&&
  !!live.value.truth&&!['boot','stopping','error'].includes(live.value.phase))
const surveying=computed(()=>manualSurvey(live.value))
const online=computed(()=>recordable.value&&(surveying.value||!['mapping','localizing'].includes(live.value.phase)))
const access=useSimulationControl({live,online,act,send,clear:clearInputs,fail,matches:matchesTask,returnRun:draft?.returnRun})
const {state:control,movable,canEnable,returning}=access
const manual=computed(()=>!navigation.value||surveying.value||!!control.saving||control.granted||control.waiting?.intent==='hold')
const autoSurvey=computed(()=>live.value.phase==='mapping'&&live.value.autoSurvey!==false&&!surveying.value&&!control.saving&&!live.value.saving)
const locationStatus=computed(()=>{
  const s=live.value
  if(session.failed)return '连接中断'
  if(playback.replaying)return '只读回放'
  if(!s.active)return ''
  if(s.phase==='mapping')return s.surveyPaused?'建图暂停':'正在建图'
  if(s.phase==='boot')return '启动中'
  if(s.phase==='localizing')return '定位中'
  if(!binding.value)return ''
  return s.localized?'已定位':'待定位'
})
const binding=computed(()=>{
  const s=live.value
  return s.map&&s.mapSaved!==false&&s.mapFrame==='map'&&/^[0-9a-f]{64}$/.test(s.mapId)&&s.phase!=='mapping'?
    {kind:'scene',id:ui.scene.id,version:s.mapId,frame:s.mapFrame,name:ui.scene.name}:null
})
const taught=ref(null),repeatLoops=ref(1),backHome=ref(false),routeEdit=ref(''),routeDelete=ref(false)
const planner=ref('Nav2')
const cmu=ref(true)
watch([experimental,()=>live.value.networkActive],([trial,network])=>{if(!trial||network)planner.value='Nav2'})
const startRange=computed(()=>{
  const frame=live.value,first=taught.value?.keys?.[0]
  if(!frame.localized||!first||!frame.position_m||!Number.isFinite(frame.lidarHeight))return null
  const [x,y,z]=frame.position_m
  return Math.hypot(x-first[0],y-first[1],z-frame.lidarHeight-first[2])
})
const locations=computed(()=>{
  const s=live.value,r=s.registration,search=r?.search
  if(!s.localized||!search?.id||!s.pose||!r.alternatePose)return null
  return {id:search.id,poses:[s.pose,r.alternatePose],scores:[search.recovered??search.best,search.alternative]}
})
watch(()=>locations.value?.id,()=>{options.showLocations=false})
const searchMargin=computed(()=>{
  const search=live.value.registration?.search
  if(!live.value.localized||search?.alternative==null||search.recovered!=null)return null
  return 100*(search.best-search.alternative)
})
let teachingRequest
async function readTeaching(){
  teachingRequest?.abort()
  const id=binding.value?.version
  taught.value=null
  routeEdit.value=''
  routeDelete.value=false
  if(!navigation.value||!id)return
  teachingRequest=new AbortController()
  const request=AbortSignal.any([signal,teachingRequest.signal])
  try{
    const data=await (await fetch('/api/scene-maps',{cache:'no-store',signal:request})).json()
    if(!request.aborted)taught.value=data.items.find(item=>item.mapId===id)?.route||null
  }catch{if(!request.aborted)fail('读取示教路线失败')}
}
watch([()=>binding.value?.version,navigation],readTeaching,{immediate:true})
async function manageRoute(op){
  if(await send(op,{mapId:binding.value.version,name:routeEdit.value}))await readTeaching()
}
async function repeatRoute(){
  if(planner.value==='Nav2'){
    const keys=taught.value.keys
    const points=keys.slice(1)
    if(backHome.value)points.push(keys[0])
    edit.patrol=points.length>1
    edit.loops=repeatLoops.value
    const stops=points.map(k=>[k[0],k[1],k===keys[0]||k[4]!=null?k[3]:null])
    if(edit.patrol)edit.stops=stops
    else select(stops[0])
    return
  }
  const version=binding.value.version
  const repeat={loops:repeatLoops.value,back:backHome.value}
  if(live.value.active)return send('repeat',repeat)
  if(await send('launch'))session.pending={repeat,version,start:performance.now()}
}
// A detour through the library releases motion but keeps the same mission log.
const result=bench.missionReport??=shallowReactive({record:null})
const history=bench.missionHistory??=missionHistory(saveResult,r=>{result.record=r})
const activity=standalone?null:(bench.simulationActivity??=simulationActivity())
const sourceRecording=()=>recorder.value?.active?recorder.value.summary?.id:undefined
const executing=computed(()=>!playback.replaying&&matchesTask(live.value)&&(
  ['running','starting','braking','paused'].includes(live.value.phase)||
  live.value.phase==='planning'&&live.value.completed>0))
const canLocate=computed(()=>!!binding.value&&online.value&&!lock.value&&!editingLocked.value&&
  ['ready','paused','preview','arrived','blocked'].includes(live.value.phase)&&
  settled(live.value))
function applyPlaces({patrol,points,loops}){
  if(goalLocked.value||!binding.value)return
  const targets=points.map(fromPlace)
  if(patrol)editStops(targets)
  else {setPatrol(false);select(targets[0])}
  edit.loops=loops
  resetSelection()
}
const surveyInFlight=computed(()=>autoSurvey.value||live.value.phase==='boot')
function pauseSurvey(){
  if(live.value.surveyPaused)return
  act(()=>send('pause'))
}
function clearInputs(){
  const moving=!!watchToken||session.busy
  generation++
  watchToken=null
  session.pending=null
  session.restarting=false
  if(sticks.state.selected!==null)sticks.togglePad()
  if(sticks.state.visible)sticks.toggle()
  controls.clear()
  return moving
}
function switchMode(task){
  if(ui.task===task)return
  if(surveyInFlight.value)pauseSurvey()
  else access.stop()
  utilities.value?.hidePopover()
  layerMenu.value?.hidePopover()
  ui.task=task
  ui.tool='pick'
  ui.feedback=false
  controls.resetSpeeds()
}
function stop(lock){
  if(control.saving)return
  if(autoSurvey.value&&!playback.replaying)return pauseSurvey()
  access.stop(lock)
}
function suspend(){
  if(surveyInFlight.value)return pauseSurvey()
  if(control.granted||control.waiting||watchToken||session.busy||['running','starting','manual'].includes(live.value.phase))access.stop()
  else access.release()
}
if(route)watch(()=>route.fullPath,()=>{
  if(route.name==='navigation'&&route.query.mode!=='mujoco')switchMode(routeTask())
},{flush:'sync'})
function restart(){
  access.release()
  finishCapture()
  act(async()=>{if(await send('shutdown'))session.restarting=true})
}
function finishCapture(){recorder.value?.stop()}
function closeFeedback(){ui.feedback=false;feedbackButton.value.focus()}
const phaseMessage=computed(()=>{
  if(session.notice)return session.notice
  if(scenes.stopping)return '正在等待仿真停止…'
  if(live.value.surveyPaused)return '自动扫描已暂停，已保留进度'
  if(session.restarting)return '正在重置场景…'
  if(scenes.target?.mapId)return '正在载入地图…'
  if(scenes.target?.scene)return '正在载入场景…'
  if(control.saving||live.value.saving)return '正在生成栅格地图…'
  if(surveying.value&&!live.value.map)return '等待首张 SLAM 地图…'
  if(playback.replaying)return ''
  if(control.waiting)return '正在确认仿真已停止…'
  if(navigation.value&&stale.value&&!outside.value)return '目标已变化，原路径已失效。'
  if(session.live.note)return session.live.note
  if(movable.value)return session.live.down?'已趴下':''
  if(session.pending&&session.live.phase==='offline')return '正在启动本机仿真…'
  if(session.live.phase==='boot')return `正在启动 ROS 2 和 MuJoCo · ${Math.floor(session.live.age||0)} 秒`
  if(navigation.value&&binding.value&&live.value.active&&!inflight.value&&!live.value.localized)return '定位未就绪，请重新定位'
  if(navigation.value&&(!taught.value||planner.value==='Nav2')&&!goalLocked.value&&outside.value)return '目标超出地图范围，请重新选点'
  return scenes.error
})
const running=computed(()=>live.value.phase==='running')
const lock=computed(()=>switching.value||session.busy||!live.value.phase)
const sceneTargetsNow=computed(()=>sceneTargets(ui.scene.missing?arena:ui.scene))
const editingLocked=computed(()=>control.granted||!!control.waiting||!!control.confirmation)
const goalLocked=computed(()=>!binding.value||playback.replaying||editingLocked.value||running.value||!!session.pending||inflight.value||lock.value||session.restarting)
const boxLocked=computed(()=>!navigation.value||editingLocked.value||lock.value||!online.value||inflight.value||live.value.phase==='arrived')
function inMap([x,y]){
  const g=live.value.map
  if(!g)return false
  const i=Math.floor((x-g.x)/g.res),j=Math.floor((y-g.y)/g.res)
  return i>=0&&j>=0&&i<g.w&&j<g.h
}
const outside=computed(()=>!!binding.value&&!editTargets.value.every(inMap))
const planLocked=computed(()=>goalLocked.value||outside.value||live.value.active&&!live.value.localized||ui.scene.missing||session.failed||live.value.phase==='manual'||edit.patrol&&edit.stops.length<2)
const resumable=computed(()=>{
  const s=live.value
  const retry=s.phase==='blocked'&&s.goal&&planner.value==='Nav2'&&!s.scanPlanner
  return (retry||['preview','paused'].includes(s.phase))&&matchesTask(s)
})
const stale=computed(()=>['preview','paused'].includes(live.value.phase)&&!!live.value.goal&&!resumable.value)
const goLocked=computed(()=>running.value?!!control.waiting||playback.replaying:
  planLocked.value||planner.value!=='Nav2'&&!resumable.value)
const goLabel=computed(()=>{
  if(running.value)return '暂停'
  const task=patrol.value?'巡检':'导航'
  if(resumable.value&&live.value.phase==='blocked')return patrol.value?'重试当前站':'重试导航'
  if(resumable.value&&live.value.phase==='paused')return returning.value?'返回任务':'继续'+task
  return (live.value.active?'开始':'启动并')+task
})
const canReplayClip=computed(()=>!recorder.value?.active&&playback.canReplayClip)
const source=computed(()=>{
  if(session.failed)return '连接中断'
  if(playback.replaying)return (playback.isClip?'本次回放':'实录回放')+' · '+(playback.playing?'播放中':playback.ended?'已结束':'已暂停')
  if(session.live.active)return session.live.phase==='mapping'?'实时建图':localScan.value?'激光预览 · 里程计':'实时仿真'
  return session.live.map?(session.live.mapSaved?'已保存的地图':'当前地图'):'场景预览'
})
const metricsVisible=computed(()=>playback.replaying||session.live.active&&session.live.phase!=='boot')
const savedCloud=ref(null)
watch(()=>live.value.mapId,async(id,_,cleanup)=>{
  savedCloud.value=null
  if(!id)return
  const controller=new AbortController()
  cleanup(()=>controller.abort())
  try{
    const response=await fetch('/api/scene-maps/'+id+'?format=xyz',{signal:controller.signal})
    if(!response.ok)return
    const points=new Float32Array(await response.arrayBuffer())
    if(!controller.signal.aborted)savedCloud.value={id,points}
  }catch(e){if(!controller.signal.aborted)fail('无法读取三维地图')}
},{immediate:true})
const current=computed(()=>{
  if(playback.replaying)return playback.frame
  const shown=session.shown
  const s=savedCloud.value&&shown.mapId===savedCloud.value.id?{...shown,cloud:savedCloud.value.points}:shown
  if(navigation.value&&taught.value&&(!s.scanPlanner||!s.goal))return {...s,reference:taught.value.keys}
  if(!navigation.value||matchesTask(s))return s
  return {...s,path:[],arc:[],candidates:[],waypoint_index:null,completed:0,route_ids:[]}
})
const localScan=computed(()=>!!(!current.value.map&&current.value.scan?.length&&current.value.pose))
const overview=computed(()=>!!ui.heights&&!current.value.active&&(!current.value.map||options.showTerrain))
const phaseLabel=computed(()=>{
  const phase=current.value.phase
  if(navigation.value&&!playback.replaying&&stale.value&&phase==='preview')return '待开始'
  const label=phase==='arrived'&&current.value.nearby?.length?'含就近停靠':phases[phase]
  return (playback.replaying?'回放 · ':'')+(label||'—')
})
const patrol=computed(()=>playback.replaying?!!current.value.waypoints?.length:edit.patrol)
const stops=computed(()=>{
  const s=current.value
  if(playback.replaying)return s.waypoints||[]
  if(!edit.patrol||!matchesTask(s)||!['preview','starting','running','paused','braking','arrived'].includes(s.phase))return edit.stops
  return s.waypoints
})
const progress=computed(()=>routeProgress(current.value))
const activeStop=computed(()=>current.value.waypoint_index??-1)
const completed=computed(()=>current.value.phase==='arrived'&&!patrol.value&&matchesTask(current.value)?1:progress.value.completed)
const planLabel=computed(()=>{
  if(session.pending||live.value.phase==='planning')return '规划中…'
  if(!live.value.active)return '启动并预览'
  return patrol.value&&completed.value?'从首站预览':'预览路径'
})
const length=computed(()=>current.value.path?.reduce((sum,q,i,list)=>
  i?sum+Math.hypot(q[0]-list[i-1][0],q[1]-list[i-1][1]):0,0))
const goal=computed(()=>{
  const s=current.value
  if(s.phase==='mapping'||(!navigation.value||!binding.value)&&!playback.replaying)return null
  if(s.scanPlanner&&s.goal)return s.goal
  if(patrol.value)return stops.value[Math.max(0,activeStop.value)]||null
  return playback.replaying?singleGoal(s)||(playback.isClip?null:sceneTargetsNow.value.selected):edit.selected
})
const navPanel=ref(null)
const overlay=computed(()=>navigation.value&&!navPanel.value?.browsingRoutes&&binding.value&&!goalLocked.value&&!executing.value&&!options.showTerrain)
const routePreview=computed(()=>navigation.value&&!options.showTerrain?navPanel.value?.routePreview:null)
const pointLibrary=computed(()=>navigation.value?navPanel.value?.library:null)
const canEditMap=computed(()=>overlay.value&&!navPanel.value?.readOnlyRoute&&!navPanel.value?.saving)
const editorRoute=computed(()=>pointLibrary.value?.markers??places.value.map(p=>[p.x,p.y,p.yaw]))
const libraryTargets=computed(()=>(routePreview.value?.markers??pointLibrary.value?.markers)?.map(([x,y,yaw])=>fromPlace({x,y,yaw})))
function selectMarker(i){
  if(pointLibrary.value)pointLibrary.value.select(i)
  else selectedStation.value=i
}
function resetSelection(){
  selectedStation.value=patrol.value?-1:editTargets.value.length-1
}
watch([()=>binding.value?.version,patrol],resetSelection)
watch([current,goal,()=>ui.world,stops,patrol,goalLocked,options,capture,overlay,canEditMap,visibleViews,libraryTargets],([s,target,scene],[prev,oldGoal,oldScene])=>{
  if(!s.phase)return
  const initial=scene!==oldScene||!prev?.phase
  const showMarkers=!!(overlay.value||routePreview.value)
  const route=showMarkers?(libraryTargets.value??editTargets.value):patrol.value&&target?stops.value:[]
  if(visibleViews.value.includes('map'))mapper.update(s,libraryTargets.value?null:target,route,!!canEditMap.value,showMarkers)
  if(visibleViews.value.includes('scene'))scene?.update(s,target,initial||target!==oldGoal&&!playback.replaying||playback.replaying&&!playback.playing)
},{flush:'post'})
function fail(msg){session.notice=msg;session.pending=null}
// Retain the accepted task across page changes and manual detours. Never
// send display metadata to the simulator or infer labels from the catalog.
const submitted=ref(draft?.submitted??null)
const execution=computed(()=>{
  const active=submitted.value
  return active?.run===live.value.run&&matchesExecution(active?.snapshot,live.value,true)?active.snapshot:null
})
async function send(op,params={},snapshot){
  if(session.busy||signal.aborted)return false
  try{
    session.request=dispatch(op,params,snapshot)
    return await session.request
  }finally{session.request=null}
}
async function dispatch(op,params,snapshot){
  // A running pre-upgrade supervisor may start moving on an ordinary launch.
  if(['launch','survey','rebuild'].includes(op)&&typeof live.value.localized!=='boolean'){
    fail('仿真服务版本过旧，请重启本机工作台')
    return false
  }
  if(['plan','patrol','go','resume'].includes(op)&&!autoSurvey.value&&(!binding.value||!live.value.localized)){
    fail('请先选择兼容地图并完成定位')
    return false
  }
  if(['mode','store_map','rebuild','survey','load_map','launch'].includes(op))session.notice=''
  const ticket=generation
  const {run,revision}=session.live
  const taskBinding=binding.value
  if(op==='resume')snapshot=execution.value
  const linked=['repeat','plan','patrol','go','resume','relocalize'].includes(op)&&taskBinding
  if(op==='launch'&&experimental.value&&navigation.value&&planner.value==='Nav2'&&cmu.value)params={...params,cmu:true}
  if(op==='go')params={...params,planner:experimental.value&&planner.value==='SCAN-Planner'?'scan':'nav2'}
  const command=linked?{mapId:taskBinding.version,mapFrame:taskBinding.frame,...params}:params
  try{
    const response=await fetch('/api/control',{method:'POST',headers:{'Content-Type':'application/json'},
      signal:AbortSignal.any([signal,AbortSignal.timeout(2500)]),body:JSON.stringify({op,run,revision,sent_ms:Date.now(),...command})})
    const data=await response.json()
    if(!response.ok)throw Error(data.error||'操作被拒绝')
    if(data.revision!=null&&session.live.run===run&&data.revision>session.live.revision)session.live={...session.live,revision:data.revision}
    if(signal.aborted)return false
    // A quick stop can revoke the controls before the drive acknowledgement arrives.
    // Keep its receipt in the same run, without restoring the cancelled watch token.
    if(ticket===generation||op==='drive'&&live.value.active&&live.value.run===run)
      activity?.accepted(op,command,live.value,ui.scene,sourceRecording())
    if(ticket!==generation)return false
    if(op==='go'||(op==='resume'&&!autoSurvey.value)){
      result.record=null
      // The direct-start receipt may still carry the previous task's final frame.
      const initial=op==='go'&&('x' in params||params.waypoints)
        ?{...live.value,completed:0,path:[],waypoints:params.waypoints}:live.value
      if(op==='go')submitted.value={run,snapshot}
      history.begin(initial,snapshot?.binding??taskBinding,snapshot?.route,snapshot?.total??total.value,sourceRecording())
    }
    if(['cancel','shutdown','plan','patrol','repeat'].includes(op))submitted.value=null
    if(op==='cancel')history.finish('cancelled')
    if(op==='shutdown')history.finish('interrupted','已结束仿真')
    if(op==='plan'||op==='patrol'){
      result.record=null
      history.finish('cancelled','已重新规划')
    }
    if(op!=='crate'&&op!=='store_map')watchToken=data.watch??null
    if(watchToken)poll()
    return true
  }catch(e){
    if(ticket===generation&&!signal.aborted){
      if(op==='drive')access.release()
      fail(e.message)
    }
    return false
  }
}
let queue=Promise.resolve()
function act(task){
  const ticket=generation
  queue=queue.then(async()=>{
    while(session.request&&!signal.aborted&&ticket===generation)await session.request
    if(signal.aborted||ticket!==generation)return
    session.notice=''
    await task()
  }).catch(e=>{if(ticket===generation)fail(e.message)})
}
function plan(execute=false){
  if(planLocked.value)return
  leave()
  const target=planTarget()
  const snapshot=execute?navPanel.value?.capture():null
  const version=binding.value?.version
  const {run,revision,phase}=live.value
  act(async()=>{
    if(binding.value?.version!==version||live.value.run!==run||live.value.revision!==revision||live.value.phase!==phase)return
    if(!session.live.active){
      if(!await send('launch'))return
      session.pending={target,version,execute,snapshot,start:performance.now()}
    }else await submit(target,execute,snapshot)
  })
}
function go(){
  if(goLocked.value)return
  if(running.value)return access.stop()
  if(returning.value&&live.value.phase==='paused')return access.ask()
  if(!resumable.value)return plan(true)
  const snapshot=navPanel.value?.capture()
  const {run,revision,phase}=live.value
  act(()=>{
    if(goLocked.value||live.value.run!==run||live.value.revision!==revision||live.value.phase!==phase)return
    return send(phase==='preview'?'go':'resume',{},snapshot)
  })
}
function submit(target,execute,snapshot){
  session.pending=null
  control.returnRun=null
  if(execute){
    if(control.granted||document.hidden||planner.value!=='Nav2')return fail('已取消启动，请确认控制权和规划器后重试')
    return send('go',target,snapshot)
  }
  return send(target.waypoints?'patrol':'plan',options.showCandidates?{...target,candidates:true}:target)
}
function advance(){
  if(!session.pending||session.busy)return
  if(session.live.phase==='error'||performance.now()-session.pending.start>180000){
    fail('任务未启动，请检查仿真环境状态');return
  }
  if(session.live.phase==='unmapped')return fail('未载入兼容地图，请重新选择。')
  if(session.live.phase==='ready'&&session.live.localized&&navigation.value){
    if(session.pending.version&&session.pending.version!==binding.value?.version)
      return fail('地图已变化，请重新选择目标。')
    if(session.pending.repeat){
      const {repeat}=session.pending
      session.pending=null
      if(!control.granted&&!document.hidden)return send('repeat',repeat)
      return fail('已取消自动启动，请确认控制权并重新开始巡检')
    }
    submit(session.pending.target,session.pending.execute,session.pending.snapshot)
  }
}
let firstState
const switchPrompt=useTemplateRef('switchPrompt')
function pickScene(scene,name){
  return pickResource({scene,name})
}
async function pickResource(target){
  if(!live.value.phase)await firstState
  if(signal.aborted)return
  const s=live.value
  if(target.scene===ui.scene.id||target.mapId&&target.mapId===s.mapId)return
  if(target.scene&&!scenes.items.some(item=>item.id===target.scene))return fail('该场景尚未安装')
  if(target.mapId&&!/^[a-f0-9]{64}$/.test(target.mapId))return fail('地图版本无效')
  if(switching.value||session.restarting||session.failed||
     s.saving||control.saving||control.waiting?.intent==='save'||!s.phase||s.phase==='stopping'||
     !target.scene&&['boot','localizing'].includes(s.phase)){
    session.notice='仿真状态尚未就绪，请稍后重新选择'
    return
  }
  const {op,prompt}=switchPlan(target,s,{manual:control.granted,recording:recorder.value?.active,
    replaying:playback.replaying,pending:session.pending})
  const {run,revision,mapId}=s
  if(!prompt&&session.busy){session.notice='请等待当前操作完成';return}
  if(prompt){
    const canStop=s.active&&(control.granted||!settled(s)||autoSurvey.value||['planning','starting','running'].includes(s.phase))
    const accepted=await switchPrompt.value.ask({...prompt,stop:canStop?()=>stop(true):null})
    if(!accepted||signal.aborted)return
    const latest=live.value
    if(run!==latest.run||revision!==latest.revision||mapId!==latest.mapId||s.scene!==latest.scene||
       s.active!==latest.active||latest.saving||lock.value||session.failed){
      session.notice='仿真状态已变化，请重新选择'
      return
    }
  }
  access.release()
  finishCapture()
  if(playback.replaying)leave()
  session.notice=''
  const ticket=generation
  if(op){
    scenes.stopping=true
    try{
      if(!await send(op)||ticket!==generation)return
      const request={op,run,mapId,frame:live.value.frame,revision:live.value.revision}
      const deadline=performance.now()+16000
      while(!switchReady(request,live.value)){
        if(performance.now()>deadline)throw Error('未确认停止，请检查仿真状态后重试')
        await new Promise(resolve=>setTimeout(resolve,60))
        if(signal.aborted||ticket!==generation)return
      }
    }catch(e){return fail(e.message)}
    finally{scenes.stopping=false}
  }
  scenes.target=target
  const sent=target.scene
    ?await send('scene',{scene:target.scene})
    :await send('load_map',{mapId:target.mapId,mapFrame:'map'})
  if(!sent)scenes.target=null
  else poll()
}
function confirmResource(s){
  const target=scenes.target
  if(!target||session.busy)return
  if(!target.scene&&(s.phase==='boot'||s.phase==='localizing'&&s.mapId!==target.mapId))return
  scenes.target=null
  if(target.scene){
    if(target.scene!==ui.scene.id)return fail('场景已变化，请重新选择')
    if(target.version&&navigation.value)pickResource({mapId:target.version,name:target.version.slice(0,7)})
  }else if(target.mapId!==s.mapId)fail(s.note||'未载入指定地图，请重新选择')
}
function openCapture(){
  if(standalone)switchMode('capture')
  else bench.open(bench.links.collect)
}
// Apply a world change only when the supervisor confirms it. Another tab may
// switch scenes while this tab still holds a preview or a local patrol draft.
function adoptScene(next,initial){
  const id=next.scene||arena.id
  const scene=sceneFor(scenes.items,next)||{id,name:id,missing:true}
  const changed=!initial||id!==(draft?.scene||arena.id)||scene.version!==draft?.version
  ui.scene=scene
  result.record=null
  ui.floor=ui.heights=null
  options.showTerrain=false
  if(changed){
    access.release()
    finishCapture()
    lastMap=null
    control.returnRun=null
    session.notice=''
    playback.reset()
    resetDraft(sceneTargetsNow.value)
    Object.assign(ui,{tool:'pick',cursor:'map · m',lens:'follow'})
    mapper.fit()
  }
  return changed||!draft
}
async function poll(){
  if(polling||signal.aborted)return
  polling=true
  try{
    const headers=watchToken?{'X-Simulation-Watch':watchToken}:{}
    const r=await fetch('/api/state',{headers,signal:AbortSignal.any([signal,AbortSignal.timeout(2400)])})
    if(!r.ok)throw Error('状态读取失败')
    const next=await r.json()
    if(signal.aborted)return
    await acceptFrame(next)
  }catch(e){
    if(signal.aborted)return
    session.failed=true
    access.release()
    fail('服务已断开，请检查本机导航进程')
  }
  finally{polling=false}
}
async function acceptFrame(next){
  if(next.run===session.live.run&&next.revision<session.live.revision)return
  const initial=!session.live.phase
  const switched=initial||session.live.scene!==next.scene||session.live.sceneVersion!==next.sceneVersion
  const restore=switched&&adoptScene(next,initial)
  if(!switched&&session.live.active&&session.live.run!==next.run)access.release()
  if(recorder.value?.active)sample(next,switched?null:session.live)
  if(next.active){
    options.showTerrain=false
    playback.cancelLoad()
  }
  if(lastMap&&(next.mapId&&lastMap!==next.mapId||['mapping','unmapped'].includes(next.phase))){
    const custom=resetDraft(sceneTargetsNow.value)
    control.returnRun=null
    if(custom&&navigation.value)session.notice='地图已更新，旧版目标已清除'
    mapper.fit()
  }
  if(!['boot','stopping','localizing'].includes(next.phase))lastMap=next.mapId
  if(next.active&&next.goal&&(restore||!switched&&next.phase==='running'&&!matchesTask(next)))restoreTask(next)
  const previousPhase=session.live.phase
  session.live=next
  confirmResource(next)
  const recording=sourceRecording()
  history.observe(next,recording)
  activity?.observe(next,ui.scene,recording)
  if(session.restarting&&!session.live.active&&!session.busy){
    session.restarting=false
    if(next.phase==='offline')await send('launch')
  }
  if(!next.active||next.phase==='error'||(previousPhase!==next.phase&&['arrived','blocked'].includes(next.phase)))watchToken=null
  playback.observeMap()
  if(session.failed)session.notice=''
  session.failed=next.active&&!['boot','stopping'].includes(next.phase)&&next.age>4
  if(session.failed){access.release();fail('仿真反馈已过期');return}
  access.observe()
  if(playback.interrupted)leave()
  if(!playback.replaying){
    playback.showLive()
    advance()
  }
}
function setPatrol(enabled){
  if(goalLocked.value)return
  session.notice=''
  ui.tool='pick'
  edit.patrol=enabled
}
function editStops(points){
  if(goalLocked.value)return
  setPatrol(true)
  edit.stops=points
}
function point(goal){
  if(!navigation.value||navPanel.value?.browsingRoutes||playback.replaying||goalLocked.value||!session.shown.map)return
  const [x,y]=goal
  if(!inMap(goal)){
    fail('请在地图范围内选点');return
  }
  if(pointLibrary.value)return pointLibrary.value.pick(x,y,goal[2]==null?null:deg(goal[2]),()=>routeOverlay.value?.dismiss())
  leave();session.notice=''
  const pose=[x,y,goal[2]===null?null:deg(goal[2])*Math.PI/180]
  if(edit.patrol)return navPanel.value?.startAt(x,y,goal[2]==null?null:deg(goal[2]))
  select(pose)
  selectedStation.value=editTargets.value.length-1
}
function obstacle([x,y]){
  if(!boxLocked.value)act(()=>send('crate',{x,y}))
}
function shutdown(){
  access.release();finishCapture();leave()
  act(()=>send('shutdown'))
}
function cancel(){access.release();if(session.live.goal)act(()=>send('cancel'))}
function chooseGoal(e){
  edit.preset=e.target.value
  leave();session.notice=''
  if(e.target.value!=='custom'){
    const [x,y,a]=e.target.value.split(',').map(Number)
    edit.selected=[x,y,a*Math.PI/180]
  }
}
function reorder(points){
  // Retain the original radians and point IDs when only the order changes.
  const originals=new Map(places.value.map((p,i)=>[p,edit.stops[i]]))
  editStops(points.map(p=>originals.get(p)??fromPlace(p)))
}
const navDeck=ref(null),routeOverlay=ref(null)
function startPick(){
  options.showTerrain=false
  ui.tool='pick'
  navDeck.value.reveal('map')
}
function orientStation(){
  startPick()
  nextTick(()=>routeOverlay.value?.orient())
}
function editStation(index,patch){
  if(pointLibrary.value)return pointLibrary.value.move(index,patch)
  if(goalLocked.value||!places.value[index])return
  const target=fromPlace({...places.value[index],...patch,pointId:undefined})
  if(edit.patrol)editStops(edit.stops.with(index,target))
  else select(target)
}
const controls=useTeleop({ui,config:simulationControlConfig(config),act,signal,available:()=>movable.value,
  device:useSimulationModes(live,movable,send),
  drive:params=>send('drive',live.value.sport?params:{...params,gait:live.value.gait||'trot'}),stop,suspend
})
const sticks=useSticks({set:controls.steer,ready:()=>movable.value&&!controls.keys.size})
const gamepadLabel=computed(()=>sticks.state.selected===null?'启用手柄':'停用手柄')
watch(()=>ui.lens,()=>ui.world?.draw())
async function loadWorld(){
  try{
    const {world}=await import('../../shared/renderers/world.js')
    if(signal.aborted)return
    const renderer=await world(signal,ui,sceneHost.value)
    if(signal.aborted)renderer.dispose()
    else ui.world=renderer
  }catch{if(!signal.aborted)ui.modelHint='三维模型不可用，二维地图仍可操作'}
}
async function initialize(){
  try{
    const items=await sceneCatalog(signal)
    if(!signal.aborted)scenes.items=items
  }catch{if(!signal.aborted)scenes.error='场景目录读取失败，请刷新重试'}
  await poll()
}
onMounted(async()=>{
  mapper=chart(mapCanvas.value,ui,options,point,obstacle)
  loadWorld()
  firstState=initialize()
  await firstState
  if(signal.aborted)return
  const timer=setInterval(poll,100)
  signal.addEventListener('abort',()=>clearInterval(timer),{once:true})
  if(bench.requestedScene){
    const {requestedScene:id,requestedMapId:version}=bench
    bench.requestedScene=bench.requestedMapId=''
    if(id!==ui.scene.id)pickResource({scene:id,name:scenes.items.find(s=>s.id===id)?.name,version})
    else if(version)pickResource({mapId:version,name:version.slice(0,7)})
  }
})
function releasePage(event){
  const {run,revision,phase,active}=session.live
  const released=access.release()
  if(active&&(surveyInFlight.value&&!session.live.surveyPaused||
      released&&(surveying.value||!['boot','mapping','localizing','stopping','error'].includes(phase)))){
    fetch('/api/control',{method:'POST',headers:{'Content-Type':'application/json'},keepalive:true,
      body:JSON.stringify({op:'pause',run,revision,sent_ms:Date.now()})}).catch(()=>{})
  }
  if(event)activity?.close()
  else activity?.leave(session.live)
}
window.addEventListener('pagehide',releasePage,{signal})
onBeforeUnmount(()=>{
  bench.simulationDraft={scene:ui.scene.id,version:ui.scene.version,
    mapVersion:live.value.mapId,submitted:submitted.value,edit:{...edit},lens:ui.lens,returnRun:control.returnRun}
  releasePage()
  lifetime.abort()
  ui.world?.dispose()
})

const permission=computed(()=>{
  if(awaitingFrame.value)return ''
  if(session.failed)return '反馈中断'
  if(playback.replaying)return '只读回放'
  if(control.waiting)return '等待停止'
  if(control.granted)return navigation.value?'人工接管中':'仿真控制已启用'
  if(running.value)return patrol.value?'自动巡检中':'自主导航中'
  return '控制已锁定'
})
const remaining=computed(()=>patrol.value?'第 '+(live.value.loop||1)+' 圈 · 剩余 '+Math.max(0,total.value-completed.value)+' 站':
  '目标 '+xy(edit.selected))
const archive=computed(()=>{
  const last=recorder.value?.summary
  return last&&playback.hasClip&&last.scene===live.value.scene&&last.version===live.value.sceneVersion?last:null
})
const {survey,metrics,feedback}=useNavigationTelemetry({live,current,playback,recorder,archive})
</script>

<template>
  <div class="simDesk" :data-task="ui.task" :data-scene="ui.scene.id">
    <SwitchPrompt ref="switchPrompt"/>
    <Teleport defer to="#simActions">
    <div class="simActions">
      <div id="operateSession"></div>
      <span id="simPermission" :hidden="(!live.active&&!session.failed&&!control.waiting&&!playback.replaying)||(navigation&&playback.replaying&&!standalone)" role="status" :data-granted="control.granted">{{permission}}</span>
      <Button size="sm" v-if="!live.active&&!playback.replaying&&!session.restarting" :variant="navigation&&binding?'outline':'default'" id="launch"
              :disabled="lock||ui.scene.missing||session.failed||!!session.pending" @click="act(()=>send('launch'))"><Play/>启动仿真</Button>
      <Teleport defer to="#surveyAccess" :disabled="!capture">
      <template v-if="live.active||playback.replaying||session.restarting">
      <Button size="sm" variant="outline" v-if="manual" id="simEnable" :disabled="!control.granted&&(!canEnable||lock)"
              :aria-pressed="control.granted" @click="control.granted?access.stop():access.enable()">
        {{control.granted?'锁定控制':running?'暂停并接管':'启用仿真控制'}}
      </Button>
      <Button size="sm" variant="outline" v-else-if="!playback.replaying" id="takeover" :disabled="!canEnable||lock||live.goal&&!matchesTask(live)"
              @click="access.enable" title="先暂停，确认停止后在本页接管">{{live.goal?'人工接管':'启用仿真控制'}}</Button>
      </template>
      </Teleport>
      <Button size="sm" variant="outline" v-if="!capture&&autoSurvey&&live.surveyPaused" id="resumeSurvey" :disabled="lock" @click="act(()=>send('resume'))">继续扫描</Button>
      <button id="simStop" :hidden="!online&&!session.pending&&!autoSurvey&&!live.active" :disabled="!!control.saving||!!live.surveyPaused||!online&&!session.pending&&!autoSurvey" @click="stop(false)"
              :title="autoSurvey?'暂停自动扫描，保留当前进度':'空格停止移动，Esc 停止并锁定控制'">
        <i></i>{{autoSurvey?'暂停扫描':'停止'}}
      </button>
    </div>
    </Teleport>
    <div class="simModes" :hidden="!standalone">
      <SimulationTabs v-if="standalone" standalone :task="ui.task" @switch="switchMode"/>
      <Teleport defer to="#simSceneChoice" :disabled="standalone">
        <SceneChoice :items="scenes.items" :active="ui.scene.id" @pick="pickScene"/>
      </Teleport>
      <Teleport defer to="#operateRecord">
      <div class="recordTools" :hidden="capture">
        <SimulationRecorder ref="recorder" v-model:full="fullRecording" :mode="manual&&(live.phase!=='mapping'||surveying)?'manual':'auto'" :frame="live"
                          :capture="capture" :available="recordable" @sample="remember"/>
        <Teleport defer to="#surveyRecent" :disabled="!capture">
          <button id="recent" :hidden="capture&&!canReplayClip" aria-label="本次回放" title="本次回放" :disabled="!canReplayClip||editingLocked||lock" @click="playback.playClip()"><svg aria-hidden="true" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="m10 8 6 4-6 4Z"/></svg><span>本次回放</span></button>
        </Teleport>
      </div>
      </Teleport>
      <Teleport defer :to="navigation?'#taskSession':'#operateSession'" :disabled="standalone&&!floating">
      <div class="viewOptions">
        <Button size="sm" variant="outline" id="restart" :hidden="!live.active||playback.replaying||capture&&inflight" :disabled="lock||session.restarting||inflight||running||!!control.granted" @click="restart()"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="M3 4v6h6M3 10a9 9 0 1 1 2 8"/></svg>重置场景</Button>
        <Button size="sm" variant="ghost" id="power" class="subtle" :hidden="!live.active" :disabled="lock||live.phase==='stopping'||!!control.saving" @click="shutdown">{{live.phase==='mapping'?'放弃并结束仿真':'结束仿真'}}</Button>
      </div>
      </Teleport>
    </div>
    <div class="board navigationBoard">
      <article class="stage">
        <div class="sim-view-bar">
          <NavigationMap v-if="navigation&&!standalone" :initializing="awaitingFrame" :scene="ui.scene" :version="binding?.version" :state="locationStatus" :registration="live.registration"
                   :map-name="live.mapName" :resolution="live.map?.res" @pick="pickResource"/>
          <span v-else id="source" :data-live="!!live.active&&!session.failed&&!playback.replaying"
                v-text="overview?'地形预览':!live.active&&!playback.replaying&&!session.failed?'场景预览':source"></span>
          <small v-if="current.simBase&&!current.localization">{{current.simBase}}</small>
          <small v-if="current.localization" :title="current.simBase">{{current.localization}}</small>
          <div class="sim-toolset">
            <Button size="sm" variant="outline" v-if="recorder?.active&&!capture" class="stopRecord" @click="finishCapture">结束录制</Button>
            <Button size="sm" variant="outline" id="layers" popovertarget="layerMenu">
              <Layers/>图层
            </Button>
            <div v-if="standalone" id="simViewMenu"></div>
            <Button size="sm" variant="ghost" class="simMore" popovertarget="simUtilities" aria-label="仿真工具" title="仿真工具">
              <Ellipsis/><span>工具</span>
            </Button>
          </div>
          <div id="simUtilities" popover="auto" ref="utilities" aria-label="仿真工具">
            <div id="operateRecord"></div>
            <div id="navExtras"></div>
          </div>
        </div>
        <div id="layerMenu" ref="layerMenu" class="mapLayerMenu" popover="auto" aria-label="图层">
          <label v-if="mine&&current.map&&ui.heights&&!live.active&&!playback.replaying">
            <Switch id="showTerrain" v-model="options.showTerrain"/>预览完整地形
          </label>
          <label><Switch id="showLaser" v-model="options.showLaser"/>激光回波</label>
          <label v-if="capture&&cloudView"><Switch id="showHistory" v-model="options.showHistory" :disabled="!live.active&&!playback.replaying"/>累计激光回波</label>
          <label v-if="floating&&cloudView&&(!mine||live.active||playback.replaying)"><Switch id="showModel" v-model="options.showModel" :disabled="!current.scan?.length"/>叠加场景模型</label>
          <label v-if="navigation"><Switch id="showPlan" v-model="options.showPlan"/>计划路径</label>
          <label><Switch id="showTrail" v-model="options.showTrail"/>实际轨迹</label>
          <label v-if="floating"><Switch id="showRobot" v-model="options.showRobot" :disabled="ui.lens==='first'"/>机器人位置</label>
          <template v-if="!navigation">
            <label><Switch id="showGlobal" v-model="options.showGlobal"/>全局代价地图</label>
            <label><Switch id="showLocal" v-model="options.showLocal"/>局部代价地图</label>
          </template>
        </div>
        <div class="sim-surfaces">
          <ViewDeck ref="navDeck" :storage-key="'sim-'+ui.task" :views="simViews" :default-layout="capture?'vertical':navigation?'horizontal':'pip'" :toolbar="standalone?'#simViewMenu':'#plannerLayout'"
                    @visibility-change="visibleViews=$event">
            <template #map>
              <div class="sim-grid" @pointerdown.capture="ui.tool==='pick'&&$event.target===mapCanvas&&routeOverlay?.beginBox($event)">
                <canvas id="map" ref="mapCanvas" :data-tool="ui.tool==='pick'&&(!canEditMap)?'pan':ui.tool" :aria-label="manual?'SLAM 占据栅格，拖动平移，滚轮缩放':'SLAM 占据栅格。点击选目标，拖动设置朝向，滚轮缩放'"></canvas>
                <RouteOverlay v-if="routePreview" :markers="markers" :route="routePreview.markers" :selected="routePreview.selected"/>
                <RouteOverlay ref="routeOverlay"
                              :batch="navPanel?.batch" :placement="placement" v-else-if="overlay" :markers="markers" :route="editorRoute" :selected="pointLibrary?pointLibrary.selected:selectedStation"
                              :catalog="pointLibrary&&!navPanel?.editingRoute&&pointLibrary.selected<0" :hide-links="!!pointLibrary&&!navPanel?.editingRoute"
                              :editable="canEditMap&&ui.tool==='pick'" :project-back="p=>mapper.meter(p)" :contains="inMap"
                              @select="selectMarker" @edit="editStation"/>
                <MapTools id="mapTools" :hidden="!current.map||overview" v-model:tool="ui.tool"
                          :manual="manual" @magnify="mapper.magnify($event)" @fit="mapper.fit()">
                  <button id="box" :hidden="manual" :aria-pressed="ui.tool==='box'" @click="ui.tool='box'"  :disabled="boxLocked" title="放置临时障碍" aria-label="放置临时障碍"><svg viewBox="0 0 24 24"><path d="m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5M12 12v10"/></svg></button>
                </MapTools>
                <div id="empty" :hidden="awaitingFrame||!!current.map||localScan||overview">{{session.failed?'仿真反馈不可用':live.phase==='mapping'?'等待栅格地图…':'尚无地图'}}</div>
              </div>
            </template>
            <template #map-tools>
              <button id="followMap" :aria-pressed="options.followMap" :disabled="!current.map||!current.pose||!!overview"
                      title="跟随机器人位置，平移取消跟随" @click="options.followMap=!options.followMap">跟随</button>
            </template>
            <template #scene>
              <div id="view" ref="sceneHost">
                <div v-if="floating&&(current.cloud||current.previewXYZ||capture&&current.scan?.length)" class="sceneSwitch" role="group" aria-label="三维显示">
                  <button :aria-pressed="!cloudView" @click="cloudView=false">场景</button>
                  <button :aria-pressed="cloudView" @click="cloudView=true">点云</button>
                </div>
                <span id="modelHint" v-if="!ui.world&&ui.modelHint" role="alert">{{ui.modelHint}}</span>
                <LoadingHint v-else-if="!ui.world"><span id="modelHint" role="status">加载 AS2 模型…</span></LoadingHint>
                <span id="mapHint" v-else-if="!current.truth">{{session.failed?'仿真反馈不可用':live.active?'等待激光扫描…':'启动仿真后显示激光扫描'}}</span>
                <span class="sceneNotice" role="status" v-if="ui.sceneNotice">
                  {{ui.sceneNotice}}
                  <button v-if="ui.sceneError&&!ui.scene.missing" @click="ui.world.retry()">重试</button>
                </span>
              </div>
            </template>
            <template #scene-tools>
              <select id="lens" v-model="ui.lens" :disabled="!ui.world" aria-label="三维视角">
                <option value="follow">跟随</option><option value="free">自由</option>
                <option value="top">俯视</option><option value="first">第一人称</option>
              </select>
              <button id="resetView" aria-label="重置视角" title="重置视角" :disabled="!ui.world" @click="ui.lens='follow';ui.world.reset()">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 4v6h6M3 10a9 9 0 1 1 2 8"/></svg>
              </button>
            </template>
          </ViewDeck>
          <div v-if="mine&&Number.isFinite(current.ground)" id="terrainReadout">
            地面 {{n(current.ground)}} m · 坡度 {{n(Math.atan(Math.hypot(...(current.slope||[])))*180/Math.PI,1)}}°
          </div>
          <div id="simSticks" v-show="sticks.state.visible">
            <div v-for="i in [0,1]" :key="i" :data-stick="i" @pointerdown="sticks.start" @pointermove="sticks.move"
                 @pointerup="sticks.end" @pointercancel="sticks.lost" @lostpointercapture="sticks.lost" @contextmenu.prevent>
              <span></span><b>{{i?'转向':'移动'}}</b>
            </div>
          </div>
        </div>
        <Teleport defer to="#navLegend" :disabled="!navigation">
          <div class="legend" :hidden="capture||!visibleViews.includes('map')||!current.map&&!overview">
            <span class="robot">机身</span><span v-if="options.showLaser" class="laser">激光</span>
            <span v-if="options.showPlan&&navigation" class="path">计划路径</span>
            <span v-if="navigation&&options.showPrediction" class="arc">局部轨迹</span>
            <span v-if="options.showTrail" class="trail">实际轨迹</span>
            <small id="cursor">{{ui.cursor}}</small>
          </div>
        </Teleport>
        <div class="scrub" id="scrub" :hidden="!playback.replaying">
          <template v-if="playback.replaying">
            <select id="segment" aria-label="跳转到实录阶段" :hidden="!playback.navStart" :value="playback.cursor<playback.navStart?'map':'nav'" @change="seek($event.target.value==='map'?0:playback.navStart,true)">
              <option value="map">扫描建图</option><option value="nav">定位导航</option>
            </select>
            <button id="play" title="播放或暂停" @click="seek(playback.ended?0:playback.cursor,!playback.playing)" v-text="playback.playing?'暂停':playback.ended?'重播':'播放'"></button>
            <input id="seek" type="range" min="0" :max="playback.lastIndex" :value="playback.cursor" @input="seek(+$event.target.value,false)" aria-label="实录进度">
            <span id="position">{{n(current.elapsed,1)}} / {{n(playback.duration,1)}} s</span>
            <button id="leave" @click="leave">退出回放</button>
          </template>
        </div>
      </article>
      <aside v-show="!navigation" :data-resize-panel="!navigation?true:null" class="simSide" :class="{idle:!live.active&&!session.failed}">
        <SceneCapture v-model:section="captureSection" :visible="capture" :frame="live" :scene-name="ui.scene.name" :preset-survey="ui.scene.presetSurvey!==false" :records="records"
                      :review="playback.replaying" :recorder="recorder" :recordable="recordable" :archive="archive"
                      :blocked="!!(lock||session.failed||session.restarting||session.pending||ui.scene.missing)"
                      :access="access" :send="send" v-model:full="fullRecording" @leave="suspend"/>
        <article class="task" v-show="!capture||captureSection==='实时建图'||surveying||autoSurvey">
          <div class="bar">
            <b v-if="manual" id="taskTitle">{{!capture&&(surveying||control.saving)?'手动建图':'运动遥控'}}</b>
            <Teleport v-if="manual" defer to="#navSticks" :disabled="!navigation">
            <div class="stickTools">
              <button id="stick-toggle" title="虚拟摇杆" aria-label="虚拟摇杆" :aria-pressed="sticks.state.visible"
                      :disabled="sticks.state.blocked" @click="sticks.toggle">
                <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M4 16h16l2 5H2zM12 16V9m-4-4a4 4 0 1 0 8 0 4 4 0 1 0-8 0"/></svg>
              </button>
              <button v-if="sticks.state.available" id="pad-toggle" :title="gamepadLabel" :aria-label="gamepadLabel"
                      :aria-pressed="sticks.state.selected!==null" :disabled="sticks.state.blocked" @click="sticks.togglePad">
                <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M7 5h10q3 0 4 7l1 5q0 4-4 2l-3-3H9l-3 3q-4 2-4-2l1-5q1-7 4-7zM6 10.5h5M8.5 8v5M15 11h.1M18 9h.1"/></svg>
              </button>
            </div>
            </Teleport>
            <span v-if="!navigation" id="phase" :data-phase="current.phase">{{phaseLabel}}</span>
            <span id="surveyAccess" :hidden="playback.replaying"></span>
          </div>
          <div class="form">
            <Teleport v-if="manual" defer to="#navDevice" :disabled="!navigation">
            <div id="device-controls">
              <div v-if="navigation&&live.goal&&!surveying&&!control.saving" class="takeoverTask">
                <span>{{remaining}}</span>
                <button id="returnTask" :disabled="!returning" @click="access.returnTask">返回任务</button>
              </div>
              <MotionPad :sim="controls"/>
              <button v-if="!capture&&(surveying||control.saving)" class="returnCapture" @click="openCapture">返回采集建图</button>
              <div v-if="!capture&&!surveying&&!control.saving" class="action poseActions">
                <button id="stand" @click="controls.posture(false)" :disabled="!movable||controls.active.value">站起</button>
                <button id="down" @click="controls.posture(true)" :disabled="!movable||controls.active.value">趴下</button>
              </div>
            </div>
            </Teleport>
            <div id="operateNotice"></div>
            <Teleport defer :to="navigation?'#navNotice':capture?'#surveyNotice':'#operateNotice'">
              <p id="message" :hidden="!phaseMessage" :data-error="!!session.notice||['error','blocked'].includes(live.phase)" v-text="phaseMessage" role="status"></p>
            </Teleport>
            <Teleport defer to="#navExtras">
            <div class="extras" @click="utilities?.hidePopover()">
              <SimulationTabs v-if="!capture&&(!executing||!navigation)" :dashboard="dashboard"/>
              <a v-if="!executing||!navigation" class="sample-link" title="点云示例" aria-label="点云示例" :href="dashboard+'/pointcloud'" @click="suspend">点云示例</a>
              <button id="replay" :hidden="live.active||playback.replaying" :disabled="lock||live.active||playback.replaying||!!playback.loading||!live.replay_available"
                      @click="playback.playDemo().catch(e=>fail(e.message))">{{playback.loading?'读取中…':'实录回放'}}</button>
              <button id="clear" :disabled="playback.replaying||lock||inflight||editingLocked" :hidden="!live.crate" @click="act(()=>send('crate',{clear:true}))">移除障碍</button>
            </div>
            </Teleport>
          </div>
        </article>
        <div id="surveyFooter" v-show="capture"></div>
      </aside>
      <ResizeGrip/>
      <NavigationPanel ref="navPanel" :snapshot="execution" :contains="inMap" @pick="startPick" v-show="navigation" v-model:selected="selectedStation" :unavailable="!binding" :binding="binding" :points="places" :patrol="patrol"
                       :teaching="live.scanPlanner?.taught?taught?.name:null" :locked="!!goalLocked" :executing="executing" :manual="manual" :review="playback.replaying"
                       v-model:loops="edit.loops" :route="edit.route"
                       @route="edit.route=$event" @apply="applyPlaces" @catalog-change="syncDrafts" @edit="(i,key,value)=>editStation(i,{[key]:value})" @change="reorder" @orient="orientStation" @mode="setPatrol">
        <template #status><div id="navSticks"></div><span v-if="navigation" id="phase" :data-phase="current.phase">{{phaseLabel}}</span></template>
        <template #caption>
          <div id="taskSession">
            <button id="relocalize" v-if="binding&&live.active" :disabled="!canLocate" @click="act(()=>send('relocalize'))"
                    title="停稳后重新匹配当前地图">重新定位</button>
          </div>
          <div id="navNotice"></div>
        </template>
        <template #empty>
          <template v-if="!inflight&&!awaitingFrame">
            <b>{{session.failed?'地图状态不可用':'尚未载入地图'}}</b>
            <span v-if="!standalone">从顶部选择已有地图，或前往采集建图。</span>
            <button class="primary" @click="openCapture">前往采集建图</button>
          </template>
        </template>
        <template #review>
          <div class="navReplay">
            <div class="meta"><span>位置</span><span>{{current.pose?xy(current.pose):'—'}}</span></div>
            <div class="meta"><span>航向</span><span>{{current.pose?deg(current.pose[2])+'°':'—'}}</span></div>
            <div id="replayMetrics"></div>
          </div>
        </template>
        <template #tools>
          <button v-if="patrol&&sceneTargetsNow.example.length" id="patrolExample" :disabled="goalLocked||ui.scene.missing"
                  @click="editStops(sceneTargetsNow.example)" title="用双站示例替换当前列表">双站示例</button>
        </template>
        <template #editor>
          <div v-if="!binding&&!playback.replaying&&live.phase!=='boot'" class="surveyLine">
            请先选择已保存的地图 <a href="/simulation#capture">前往采集建图</a>
          </div>
          <div v-if="locations&&!playback.replaying&&binding" class="teachDesk locations">
            <div><button :aria-expanded="options.showLocations" @click="options.showLocations=!options.showLocations">{{options.showLocations?'收起候选':'查看两个定位'}}</button>
              <small v-if="searchMargin!=null" title="两个位置的匹配分越接近，越难单靠点云区分">候选分差 {{n(searchMargin)}}</small>
            </div>
            <template v-if="options.showLocations">
              <small>二维图中箭头表示朝向。分数来自最近一次全图搜索。</small>
              <div v-for="(p,i) in locations.poses" :key="i">
                <strong :class="i?'alternate':'primaryPose'">{{i?'B 备选':'A 当前'}}</strong>
                <span>{{n(p[0])}}, {{n(p[1])}} m · {{deg(p[2])}}°</span>
                <span>{{n(100*locations.scores[i])}} 分</span>
              </div>
              <button :disabled="!canLocate" @click="act(()=>send('relocalize',{candidate:locations.id}))">按 B 重新定位</button>
            </template>
          </div>
          <div v-if="experimental&&!taught&&!playback.replaying&&binding" class="teachDesk"><details><summary>实验设置 · {{planner}}</summary>
            <select v-model="planner" aria-label="巡检规划器"><option>SCAN-Planner</option><option>Nav2</option></select>
          </details></div>
          <div v-if="taught&&!playback.replaying" class="teachDesk">
            <div><strong>{{taught.name}}</strong><small>示教 · {{taught.keys.length}} 个关键点 · {{Math.round(taught.duration)}} 秒</small></div>
            <div v-if="planner==='SCAN-Planner'&&startRange!=null">
              <span>距示教起点 {{n(startRange)}} m</span>
            </div>
            <div v-if="routeEdit"><input v-model="routeEdit" maxlength="50"><button @click="manageRoute('rename_route')">保存</button><button @click="routeEdit=''">取消</button></div>
            <div v-else-if="routeDelete"><span>只删除路线，保留地图？</span><button @click="manageRoute('delete_route')">确认删除</button><button @click="routeDelete=false">取消</button></div>
            <div v-else>
              <select v-if="experimental" v-model="planner" aria-label="巡检规划器"><option>SCAN-Planner</option><option>Nav2</option></select>
              <button @click="routeEdit=taught.name">重命名</button>
              <button @click="routeDelete=true">删除路线</button>
            </div>
            <div><label>圈数 <input type="number" min="1" max="8" v-model.number="repeatLoops"></label>
              <label><input v-model="backHome" type="checkbox"> 返回起点</label>
            </div>
            <button class="primary" :disabled="goalLocked||live.active&&!live.localized||control.granted" @click="repeatRoute">{{planner==='Nav2'?'载入 Nav2 站点':'开始自主巡检'}}</button>
          </div>
          <label v-if="experimental&&planner==='Nav2'&&binding&&!live.active&&!playback.replaying" class="teachDesk">
            <input id="cmu" v-model="cmu" type="checkbox">实验轮廓与实时地形感知
          </label>
          <div v-if="live.active&&live.cmuFrames!=null" class="meta">AS2 多边形 · CMU 已处理 {{live.cmuFrames}} 帧</div>
          <div id="navForm" v-show="binding||playback.replaying">
            <div v-if="!patrol" class="fields"><label>目标点<select id="goal" :disabled="goalLocked||ui.scene.missing" :value="edit.preset" @change="chooseGoal">
              <option v-for="p in sceneTargetsNow.presets" :key="p.value" :value="p.value">{{p.label}}</option>
              <option value="custom">地图选点</option></select></label>
            </div>
            <div v-if="patrol&&current.route_ids?.length||length&&current.phase!=='arrived'" class="meta">
              <span v-if="patrol && current.route_ids?.length" id="routeIds" :title="current.route_ids.join(' → ')">路网引导 · {{current.route_ids.length}} 节点</span>
              <span v-if="length&&current.phase!=='arrived'" id="distance">规划 {{n(length)}} m</span>
            </div>
          </div>
        </template>
        <template #manual>
          <div id="navDevice"></div>
        </template>
        <template #execution="{names}">
          <div v-if="live.scanPlanner" class="teachDesk">
            <strong v-if="live.scanPlanner.approachingStart">前往示教起点 · {{n(startRange)}} m</strong>
            <strong v-else>SCAN-Planner · {{live.scanPlanner.index+1}} / {{live.scanPlanner.reference.length}}</strong>
            <span>{{live.scanPlanner.hz?.toFixed(2)??'—'}} Hz · 规划 {{live.scanPlanner.planningMs?.toFixed(2)??'—'}} ms</span>
            <button v-if="running" @click="send('pause')">紧急停止</button>
            <button v-else-if="['paused','blocked'].includes(live.phase)" @click="send('resume')">继续巡检</button>
          </div>
          <NavigationExecution v-if="patrol" :state="live" :names="names"/>
          <span v-else>目标 {{xy(live.goal??edit.selected)}}</span>
          <div class="executionStats">
            <span><small>当前速度 · m/s</small><strong>{{n(current.speed)}}</strong></span>
            <span v-if="live.scanPlanner"><small>已行走 · m</small><strong>{{n(live.scanPlanner.distance)}}</strong></span>
            <span v-else><small>路径长度 · m</small><strong>{{current.path?.length?n(length):'—'}}</strong></span>
          </div>
        </template>
        <template #actions>
            <div v-if="control.confirmation" class="resumeTask" role="group" aria-label="确认返回任务">
              <p>从当前位置重新规划并继续{{patrol?'巡检':'导航'}}。{{remaining}}</p>
              <div class="action">
                <Button size="sm" id="confirmResume" :disabled="lock" @click="access.confirm" class="primary">确认并继续</Button>
                <Button size="sm" variant="outline" id="stayPaused" @click="control.confirmation=null">保持暂停</Button>
              </div>
            </div>
            <NavigationActions v-else v-show="!!binding" :label="goLabel" :pausing="running" :disabled="goLocked"
              :stop-label="!playback.replaying&&(session.pending||live.active&&live.goal&&live.phase!=='arrived')?'取消':''"
              :stop-disabled="lock||!!control.waiting" @submit="go" @stop="cancel">
              <template #preview>
              <button id="plan" :hidden="executing&&live.phase!=='paused'" :class="{primary:goLocked&&!planLocked}" :disabled="planLocked" @click="plan()">{{planLabel}}</button>
              </template>
            </NavigationActions>
          <div v-if="live.stopSource && live.phase==='running' && live.goal && live.pose" class="meta">
            碰撞监控停车 · {{live.stopSource}} · 当前位置 {{xy(live.pose)}} · 距目标
            {{(100*Math.hypot(live.pose[0]-live.goal[0],live.pose[1]-live.goal[1])).toFixed(1)}} cm · 未到站
          </div>
          <div v-if="live.approachSource && (live.phase==='running'||live.phase==='manual'||live.manualMapping)" class="meta">碰撞监控 · {{ live.approachSource.startsWith('CBF-QP') ? live.approachSource : '预测减速' }}</div>
          <div v-if="live.networkActive && live.phase==='running' && live.routeEdge" class="meta">
            当前路段 {{live.routeEdge}}{{live.rerouted?' · 已重新选路':''}}
          </div>
          <NearbyStops :stops="result.record?.nearby||live.nearby"/>
          <div class="taskResult" v-if="result.record" role="status">
            <span v-if="result.record.error">{{result.record.error}}</span>
            <template v-else>
              <span>
                {{result.record.status==='completed'?'已完成 · 含就近停靠':result.record.status==='arrived'?'已完成':result.record.status==='cancelled'?'已取消':'任务中止'}}
                · {{result.record.completed}} / {{result.record.total}} 站
                <template v-if="Number.isFinite(result.record.travel)"> · 实际 {{n(result.record.travel)}} m</template>
              </span>
              <a :href="records+'patrol/results/'+result.record.id">查看轨迹</a>
            </template>
          </div>

        </template>
        <template #advanced>
          <div v-if="navigation" class="advancedLayers">
            <label><Switch id="showPrediction" v-model="options.showPrediction"/>局部预测轨迹</label>
            <label><Switch id="showCandidates" v-model="options.showCandidates"/>候选轨迹（下次预览生效）</label>
            <label><Switch id="showStop" :disabled="!current.stopZone" v-model="options.showStop"/>碰撞停止区</label>
            <label><Switch id="showGlobal" v-model="options.showGlobal"/>全局代价地图</label>
            <label><Switch id="showLocal" v-model="options.showLocal"/>局部代价地图</label>
          </div>
          <div id="navMetrics"></div>
          <NavigationDiagnostics v-if="navigation" :frame="current"/>
        </template>
      </NavigationPanel>
    </div>
    <div class="simStrip">
    <div id="navLegend"></div>
    <small id="coords" v-if="!capture&&current.pose">{{xy(current.pose)}} · 航向 {{deg(current.pose[2])}}°</small>
    <div v-if="capture" id="survey" aria-label="仿真感知预览">
      <span v-for="[label,value] in survey" :key="label">{{label}} <b>{{value}}</b></span>
    </div>
    <Teleport defer :to="navigation?(playback.replaying?'#replayMetrics':'#navMetrics'):'#surveyMetrics'" :disabled="!floating">
    <section id="metrics" aria-label="运行指标" :hidden="!metricsVisible">
      <div v-for="[id,label,value] in metrics" :key="id"><small v-text="label"></small><strong :id="id" v-text="metricsVisible?value:'—'"></strong></div>
    </section>
    </Teleport>
    <small id="resolution" :hidden="capture||!current.map&&!overview" title="栅格分辨率">{{overview?'地形 · '+gridResolution(ui.scene.terrain.res):current.map?'SLAM · '+gridResolution(current.map.res):''}}</small>
    <button id="showFeedback" ref="feedbackButton" :aria-expanded="ui.feedback" @click="ui.feedback=!ui.feedback" aria-controls="feedback"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12h5l3-8 4 16 3-8h5"/></svg>关节反馈</button>
    </div>
    <article class="feedback" id="feedback" :hidden="!ui.feedback">
      <div class="bar"><b>关节角度 · 运动学估算</b><button id="closeFeedback" @click="closeFeedback" aria-label="关闭关节反馈"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M6 18 18 6"/></svg></button></div>
      <div id="surveyMetrics"></div>
      <div id="angles"><span v-for="(angles,leg) in feedback.legs" :key="leg"><strong v-text="leg"></strong>{{angles}}</span></div>
      <div v-if="current.body && current.velocity">
        <small id="bodyVelocity">机身速度　前向 {{n(current.velocity[0])}}　横向 {{n(current.velocity[1])}} m/s</small>
        <small> · 角速度 {{n(current.velocity[2])}} rad/s</small>
        <div><small>AS2 EDU 站立外形　{{[current.body.length,current.body.width,current.body.height].map(v=>Math.round(v*1000)).join(' × ')}} mm　约 {{current.body.mass}} kg</small></div>
      </div>
      <small id="sensor" v-text="feedback.sensor"></small>
      <footer><span id="stack">MuJoCo · {{experimental?'实验配置':live.navProfile==='onboard'?'机载基准':'配置未知'}} · ROS 2 Lyrical · {{current.localization?current.localization+' · ':''}}{{current.scanPlanner?'SCAN-Planner':planner}}</span><span v-if="patrol&&navigation&&planner==='Nav2'">{{current.networkActive?'Route Server · ':''}}NavigateToPose</span><span>AS2 · {{current.simBase||'仿真'}}</span></footer>
    </article>
  </div>
</template>

<style scoped>
.simDesk[data-task="capture"] :deep(.motionModes){display:none}
.sim-view-bar{display:flex;align-items:center;gap:10px;padding:8px 14px;min-width:0;border-bottom:1px solid var(--edge);background:var(--panel)}
.sim-view-bar :deep(.navMapSelect){flex:0 1 auto;min-width:0;padding:0;border:none}
.sim-view-bar :deep(.navMapSelect select){width:clamp(148px,20vw,290px);max-width:100%;font-weight:500}
.sim-view-bar :deep(.navLocator){min-width:0;overflow:hidden}
.sim-toolset{margin-left:auto;display:flex;align-items:center;gap:7px}
.sim-toolset>button{height:32px;background:var(--panel);border-color:var(--edge);color:var(--ink)}
.sim-toolset .stopRecord{color:var(--danger)}
.sim-toolset .simMore{anchor-name:--sim-utilities}
.sim-toolset #layers{anchor-name:--sim-layers}
.sim-view-bar:has(+ #layerMenu:popover-open) #layers{background:var(--tint);color:var(--accent)}
.sceneSwitch{position:absolute;bottom:12px;left:12px;z-index:1;display:flex;gap:2px;padding:3px;background:var(--view-tool);border:1px solid var(--view-edge);border-radius:9px}
.sceneSwitch button{min-height:28px;padding:0 11px;border:0;background:none;color:var(--view-muted)}
.sceneSwitch button[aria-pressed=true]{color:var(--view-blue);background:var(--view-selected);font-weight:600}
@container (max-width:530px){.simMore span{display:none}.sim-toolset .simMore{width:32px;padding:0}}
.sim-toolset button:hover:enabled,.sim-toolset:has(+ :popover-open) .simMore{color:var(--accent);background:var(--tint)}
#simUtilities{
  position:fixed;position-anchor:--sim-utilities;inset:auto;top:anchor(bottom);right:anchor(right);position-try-fallbacks:flip-block;
  margin:6px 0 0;width:min(330px,94vw);padding:10px;background:var(--panel);color:var(--ink);
  border:1px solid var(--edge);border-radius:12px;box-shadow:0 8px 28px #071b3626
}
.simStrip #coords{color:var(--muted);white-space:nowrap;font-variant-numeric:tabular-nums}
.simStrip:has(>#metrics:not([hidden])) #coords{display:none}
@container lab (max-width:980px){
  .sim-view-bar small,.simStrip #coords{display:none}
  .sim-view-bar{padding:7px 9px;gap:6px;flex-wrap:wrap}
}
@container lab (max-width:810px){
  .sim-view-bar :deep(.navMapSelect select){width:144px}
  .simDesk[data-task=nav] .sim-toolset{gap:4px}
}
.sim-view-bar :is(small,#source){white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sim-surfaces{position:relative;display:grid;grid-template:minmax(0,1fr)/minmax(0,1fr);min-height:0;min-width:0;flex:1}
.sim-surfaces :is(.sim-grid,#view){position:absolute;inset:0;overflow:hidden;height:100%;background:var(--view-bg)}
.sim-surfaces #lens{background:var(--view-tool);color:var(--view-ink);border:1px solid var(--view-edge);border-radius:6px;width:86px;height:32px}
.sim-surfaces #followMap{width:auto;padding-inline:7px;font-size:13px}
.sim-surfaces #resetView svg{stroke:currentColor;stroke-width:2;fill:none;width:16px;height:16px}
.sim-surfaces #simSticks{z-index:6}
.stage #layerMenu{
  position:fixed;position-anchor:--sim-layers;inset:auto;top:anchor(bottom);right:anchor(right);
  position-try-fallbacks:flip-inline,flip-block;margin:6px 0 0;max-height:60dvh;overflow:auto;
  padding:8px;gap:2px;background:var(--panel);color:var(--ink);border:1px solid var(--edge);border-radius:10px;
  box-shadow:0 8px 28px #071b3626
}
.stage #layerMenu:not(:popover-open){display:none}
.stage #layerMenu label{display:flex;align-items:center;justify-content:space-between;flex-direction:row-reverse;gap:24px;padding:8px 10px;border-radius:6px;cursor:pointer}
.stage #layerMenu{min-width:210px}
.simDesk .advancedLayers label{display:flex;align-items:center;flex-direction:row-reverse;justify-content:space-between;gap:8px;padding:5px 0;cursor:pointer}
.simDesk :deep(button[data-slot=switch][aria-checked]){padding:0;min-height:0;width:32px;height:18px;border-radius:99px;justify-content:flex-start;background:var(--edge);border:1px solid transparent}
.simDesk :deep(button[data-slot=switch][aria-checked=true]){background:#2563da}
.sim-toolset{gap:2px;padding:2px;border-radius:9px;background:var(--field)}
.sim-toolset>button[data-slot]{height:29px;border:0;box-shadow:none;background:none;color:var(--muted);padding:0 9px}
.sim-toolset>button.stopRecord{color:var(--danger)}
.stage #layerMenu label:hover{background:var(--tint)}
.sim-surfaces #terrainReadout{color:var(--view-ink);background:var(--view-tool)}
@media(max-width:700px){.sim-surfaces{flex:none;height:clamp(306px,55dvh,500px)}}
</style>

<style scoped>
.teachDesk{display:grid;gap:8px;padding:12px 0;border-bottom:1px solid #8998ad42;font-size:13px}
.teachDesk>div{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap}
.teachDesk small{opacity:.78}
.locations{font-variant-numeric:tabular-nums}
.locations .primaryPose{color:#1964bd}
.locations .alternate{color:#8642b1}
.teachDesk input[type=number]{width:52px}
.teachDesk button,.teachDesk select{min-height:30px}
</style>
