<script setup>
import {ScanLine, Square, RefreshCw, Download} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
import {useCaptureCloud} from './useCaptureCloud'
import CaptureStage from './CaptureStage.vue'
import CaptureSource from './CaptureSource.vue'
import CaptureMotion from './CaptureMotion.vue'
import RgbLive from './RgbLive.vue'
import MapSave from '../../mapping/workspace/MapSave.vue'
import {ref,shallowRef,shallowReactive,computed,inject,watch,onMounted,onBeforeUnmount,toRefs} from 'vue'
import {sensorRequest,SvgIcon} from '../../app/workspace.js'
import CumulativeCloud from '../../perception/cloud/CumulativeCloud.vue'
import {voxelColors} from '../../shared/renderers/voxelLayer.js'
import {collecting, useDevice} from '../../communication/device/device.js'

const device=useDevice()
const duration=ref(0),build=ref(true),cleanPreview=ref(true)
const copying=ref(false),localBag=ref(''),copyError=ref('')
const saving=ref(false),mapName=ref(''),named=ref(false),saveError=ref('')
const pointCount=ref(0),cellSize=ref(0),stale=ref(false)
const frame=shallowRef(null)
const standalone=inject('config').entry==='sensors'
const bench=inject('bench',{env:'real'})
const real=computed(()=>bench.env==='real')
const archives=shallowRef([]),archiveError=ref('')
async function listArchives(event){
  if(event&&!event.target.open)return
  archiveError.value=''
  try{
    const response=await fetch('/api/capture/livo')
    if(!response.ok)throw Error()
    archives.value=await response.json()
  }catch{archiveError.value='无法读取本机真彩存档'}
}
const labels={offline:'未连接',idle:'就绪',starting:'正在启动',recording:'采集中',closing:'正在封包',
  processing:'机载建图中',recorded:'录制完成',ready:'等待点云回传',syncing:'点云回传中',retry:'点云回传暂停',synced:'点云已回传',failed:'采集异常'}
const ui=shallowReactive({pending:'', task:{}, error:''})
const busy=computed(()=>!!ui.pending&&ui.pending!=='status')
const active=computed(()=>collecting(ui.task.phase))
const synced=computed(()=>ui.task.phase==='synced'&&!!ui.task.id)
const startPhase=computed(()=>['idle','recorded','synced','failed'].includes(ui.task.phase))
const canStart=computed(()=>(standalone||device.connected)&&startPhase.value&&ui.task.captureOptions&&!busy.value&&!saving.value&&!copying.value)
const size=n=>n==null?'—':(n/1048576).toFixed(1)+' MiB'
const waiting=computed(()=>ui.task.phase==='offline'&&ui.task.error?.includes('Orin'))
const disconnected=computed(()=>!standalone&&!device.connected&&['idle','offline'].includes(ui.task.phase))
const requests={start:'正在请求采集',stop:'正在请求结束',sync:'正在请求同步'}
const liveMapping=computed(()=>!!ui.task.liveMapping&&build.value)
const mappingFailed=computed(()=>liveMapping.value&&ui.task.phase==='recording'&&!!ui.task.error)
const phaseLabel=computed(()=>busy.value?requests[ui.pending]:disconnected.value?'未连接':waiting.value?'Orin 未响应':
  mappingFailed.value?'建图中断，仍在录制':
  liveMapping.value&&ui.task.phase==='recording'?'实时建图中':
  liveMapping.value&&ui.task.phase==='processing'?'正在优化地图':
  device.connected&&ui.task.phase==='offline'?'采集不可用':labels[ui.task.phase]||'未连接')
const note=computed(()=>{
  const {phase,error,warning}=ui.task
  if(disconnected.value)return ''
  const issue=ui.error||error||warning
  if(issue)return issue
  if(startPhase.value&&!ui.task.captureOptions)return '请升级 Orin 采集服务后再开始采集'
  if(startPhase.value&&!ui.task.liveMapping)return '当前服务仅支持录制原始数据'
  return ({
    ready:'移动结束后同步点云',
    processing:ui.task.cleanup?'清理点云':'',
    retry:'检查连接后重试点云回传',
  }[phase]||'')
})
const bagSize=computed(()=>{
  const bytes=ui.task.rawBytes
  return bytes>=2**30?(bytes/2**30).toFixed(2)+' GiB':size(bytes)
})
const rate=key=>{
  const n=ui.task[key],s=ui.task.seconds
  return s>0&&n!=null?(n/s).toFixed(1)+' Hz':'—'
}
let revision=0
// Orin keeps reporting the last completed job. Only show results for jobs
// observed in progress here. A start acknowledgement can still carry the old job.
let currentJob
let owner=''
watch(()=>device.panel.identity,identity=>{
  if(!identity)return
  if(owner&&identity!==owner){
    currentJob=undefined
    ui.task={}
  }
  owner=identity
},{immediate:true})
function captureStatus(data){
  const {phase,job,captureOptions,liveMapping,cleanupOptions,limit,rgbMapping,manualStop,level}=data
  if(phase==='offline'&&ui.task.rgbMapping)return {...ui.task,...data}
  if(phase==='starting')data={phase,captureOptions,liveMapping,cleanupOptions,limit,rgbMapping,manualStop,level}
  if(phase==='starting'||phase==='idle')currentJob=undefined
  // Transfer alone can be an automatic re-sync of a historical map.
  if(job&&['recording','closing','processing'].includes(phase))currentJob=job
  if(!data.rgb&&phase==='synced'&&(!job||job!==currentJob)){
    return {phase:'idle',captureOptions,liveMapping,cleanupOptions,limit,rgbMapping,manualStop,level}
  }
  return data
}
async function send(action){
  if(!real.value||busy.value||action==='status'&&ui.pending||action==='start'&&!canStart.value)return
  const token=++revision
  ui.pending=action
  if(action!=='status'){
    ui.error=''
    device.panel.collecting=true
  }
  try{
    const command={action}
    if(action==='start'){
      command.duration=duration.value
      command.build=liveMapping.value
      if(command.build&&ui.task.cleanupOptions)command.cleanPreview=cleanPreview.value
    }
    const response=await sensorRequest('./slam',command,5000)
    if(token!==revision)return
    const data=captureStatus(response)
    if(ui.task.phase!==data.phase)ui.error=''
    device.panel.collecting=collecting(data.phase)
    if(data.phase==='recording'){
      duration.value=data.duration??0
      build.value=data.build??true
      if(data.build&&data.cleanupOptions)cleanPreview.value=data.cleanPreview??true
    }
    // Preserve the last snapshot and counters through the phase-only stop
    // acknowledgment and final sync. Never carry a snapshot into another job.
    const sameJob=ui.task.job&&ui.task.job===data.job
    if(action==='start'&&data.phase==='starting'){
      const {captureOptions,liveMapping,cleanupOptions,limit,rgbMapping,manualStop,level}=ui.task
      ui.task={...data,captureOptions,liveMapping,cleanupOptions,limit,rgbMapping,manualStop,level}
    }else if((action==='stop'&&data.phase==='closing')||(action==='sync'&&data.phase==='ready'))ui.task={...ui.task,...data}
    else if(sameJob&&['closing','recorded','processing','ready','syncing','synced','retry'].includes(data.phase)){
      const {preview,track,seconds,limit,duration,frames,imu,cameraFrames,rgb}=ui.task
      ui.task={preview,track:data.preview?data.track:track,seconds,limit,duration,frames,imu,cameraFrames,rgb,...data}
    }else ui.task=data
  }catch(e){
    if(token!==revision)return
    if(action==='status')ui.task=captureStatus({phase:'offline',error:e.message})
    else ui.error=e.message
  }finally{if(token===revision){ui.pending=''}}
}
onMounted(()=>send('status'))
// Status reads the dashboard cache. Only capture needs a low-latency preview.
watch(()=>ui.task.phase==='recording',(recording,_,cleanup)=>{
  const timer=setInterval(()=>send('status'),recording?150:1200)
  cleanup(()=>clearInterval(timer))
},{immediate:true})
onBeforeUnmount(()=>{revision++})

const {task}=toRefs(ui)
// A rebuild has its own archive and counts. Keep the failed navigation job
// intact so recording downloads and the next capture still use its real ID.
watch(()=>task.value.phase==='failed'&&task.value.rgb&&task.value.job,job=>{
  if(job)listArchives()
})
const rebuild=computed(()=>task.value.job&&['failed','offline'].includes(task.value.phase)
  ?archives.value.find(item=>item.verified&&item.rebuiltFrom===task.value.job):null)
const native=computed(()=>!!task.value.rgb||task.value.rgbMapping&&
  (task.value.phase==='starting'||['idle','offline'].includes(task.value.phase)&&build.value))
const result=shallowRef(null),cloud=shallowRef(null)
const staticMap=computed(()=>result.value?.staticPoints&&result.value.pcd===task.value.id?result.value:null)
const panes=ref([])
const {history,live,saved,message,resultMessage}=useCaptureCloud(
  device,task,computed(()=>real.value?panes.value:[]),staticMap)
const display=computed(()=>saved.value??frame.value??history.value)
const cloudStatus=computed(()=>{
  const {phase,preview:encoded}=task.value
  if(history.value)return '里程计累计 · '+(history.value.xyz.length/3).toLocaleString()+' 格'
  if(saved.value)return '建图结果 · '+(saved.value.xyz.length/3).toLocaleString()+' 点'
  if(synced.value)return resultMessage.value
  if(pointCount.value){
    const label=phase!=='recording'||mappingFailed.value?'最后一次预览':stale.value?'等待更新':liveMapping.value?'FAST-LIO2 实时地图':'回传中'
    return label+' · '+pointCount.value.toLocaleString()+(cellSize.value?' 格 · 边长 '+cellSize.value+' cm':' 点')
  }
  if(mappingFailed.value)return phaseLabel.value
  if(encoded)return stale.value?'点云预览不可用':'正在生成预览'
  if(phase==='recording')return '等待 Orin 回传首帧'
  if(disconnected.value)return ''
  return active.value||phase==='failed'?phaseLabel.value:'等待采集'
})
const target=computed(()=>{
  if(!synced.value||ui.task.grid?.pending||['running','stopping'].includes(result.value?.phase))return
  return ['saved','ready'].includes(result.value?.phase)?result.value:cloud.value
})
watch(()=>target.value?.id,()=>{
  saveError.value=''
  mapName.value=target.value?.name||''
  named.value=!!target.value?.named
})
async function saveMap(name,degrees){
  const map=target.value,source=ui.task.id
  if(!map||saving.value||named.value)return
  saving.value=true
  saveError.value=''
  try{
    const op=map.phase==='ready'?'save':'save_capture'
    const saved=await sensorRequest('./maps/action',{op,id:map.id,source,name,degrees},120000)
    if(target.value?.id!==map.id||source!==ui.task.id)return
    if(op==='save')result.value=saved
    mapName.value=saved.name
    named.value=true
  }catch(e){
    if(target.value?.id===map.id)saveError.value=e.message
  }finally{saving.value=false}
}
const completedJob=computed(()=>{
  const {phase,job,rawBytes}=ui.task
  return job&&(['recorded','synced','retry'].includes(phase)||phase==='failed'&&rawBytes)?job:''
})
const recording=computed(()=>localBag.value||result.value?.dataset||ui.task.grid?.dataset)
watch(completedJob,async job=>{
  localBag.value=copyError.value=''
  if(!job||standalone)return
  try{
    const data=await sensorRequest('/api/storage/recording/lookup',{key:job})
    if(job===completedJob.value&&data.dataset)localBag.value=data.dataset
  }catch{ /* A user-initiated sync also checks existing copies. */ }
})
async function syncRaw(){
  const job=completedJob.value
  if(!job||copying.value)return
  copying.value=true
  copyError.value=''
  try{
    const data=await sensorRequest('/api/storage/recording/sync',{key:job},3600000)
    if(job===completedJob.value){
      localBag.value=data.dataset
      device.storage.result=null
      await send('status')
    }
  }catch(e){
    if(job===completedJob.value)copyError.value=e.message
  }finally{copying.value=false}
}
const resultNote=computed(()=>{
  const map=result.value
  if(map?.message)return map.message
  if(map?.phase==='saved')return map.planReason
  if(map?.phase==='ready')return '栅格预览待保存'
  if(map?.phase==='running'||map?.phase==='stopping')return map.stage==='verify'?'正在校验同次录包':'正在从同次录包生成导航栅格'
  if(ui.task.grid?.pending)return '等待本机建图服务核对原包'
  return ui.task.grid?.message||(cloud.value?'生成二维栅格需要同次采集的原始录包':'正在读取采集结果…')
})
watch(()=>ui.task.phase==='synced'?[ui.task.id,ui.task.job,ui.task.grid?.id,ui.task.grid?.pending].join('/'):null,
  (key,_,cleanup)=>{
    result.value=cloud.value=null
    if(!key||!ui.task.id||ui.task.grid?.pending)return
    const {job,id,grid}=ui.task
    let stopped=false,timer
    cleanup(()=>{stopped=true;clearTimeout(timer)})
    const matches=item=>item.remote===job&&item.pcd===id&&(!grid?.id||grid.id===item.id)
    async function update(){
      try{
        const current=grid?.id?await sensorRequest('./maps/status'):null
        if(stopped)return
        if(current&&matches(current)&&['running','stopping','ready'].includes(current.phase)){
          result.value=current
          timer=setTimeout(update,1400)
          return
        }
        const maps=await sensorRequest('./maps/list')
        if(stopped)return
        cloud.value=maps.find(m=>m.id===id)
        result.value=maps.find(matches)||(current&&matches(current)?current:null)
        if(!cloud.value&&!result.value)result.value={message:'本机没有这次采集的点云'}
      }catch{
        if(!stopped){
          result.value={message:'暂时无法读取本机建图结果'}
          timer=setTimeout(update,4500)
        }
      }
    }
    update()
  })
watch(()=>ui.task.preview?(ui.task.job??''):null,(job,_,cleanup)=>{
  if(job===null)return
  const worker=new Worker(new URL('../../perception/cloud/preview.worker.js',import.meta.url),{type:'module'})
  stale.value=false
  let staleTimer,pending=false,queued,track
  // Snapshots are independent. Keep only the newest one waiting for the
  // worker so a slow machine cannot fall further and further behind.
  function submit(encoded){
    if(!encoded)return
    if(pending){queued=encoded;return}
    track=ui.task.track
    pending=true
    worker.postMessage(encoded)
  }
  worker.onmessage=({data})=>{
    const matchedTrack=track
    pending=false
    if(queued){submit(queued);queued=null}
    if(!data){stale.value=true;return}
    frame.value={...data,track:matchedTrack}
    pointCount.value=data.xyz.length/3
    cellSize.value=Math.round(data.step*100)
    stale.value=false
    clearTimeout(staleTimer)
    staleTimer=setTimeout(()=>stale.value=true,6500)
  }
  worker.onerror=()=>{pending=false;queued=null;stale.value=true}
  const stop=watch([()=>ui.task.preview,()=>JSON.stringify(ui.task.track)],([encoded])=>submit(encoded),{immediate:true})
  cleanup(()=>{
    stop();worker.terminate();clearTimeout(staleTimer)
    frame.value=null;pointCount.value=0;cellSize.value=0
  })
},{immediate:true,flush:'post'})
</script>

<template>
<section v-if="real" id="taskDesk">
  <CaptureStage :live="live" :message="message" @visibility-change="panes=$event" v-slot="{visible,toolbar}">
    <RgbLive v-if="native" :key="rebuild?.job||task.job" :archive="rebuild?.job"
      :task="task" :visible="visible" :toolbar="toolbar"/>
    <template v-else>
    <CumulativeCloud :key="history?'odom':saved?.cameraInit===false?task.id:task.job" capture :paused="!visible" :toolbar="toolbar"
      :frame="display" :track="display?.track" :status="cloudStatus"/>
    <div v-if="!history&&!saved&&cellSize" class="cloudHeights">低处<i :style="{background:'linear-gradient(to right,'+voxelColors.join(',')+')'}"></i>高处</div>
    <span v-if="history" class="odomLabel" :title="cloudStatus">里程计累计</span>
    <div v-if="!display" class="cloudIdle" aria-hidden="true"><SvgIcon name="scan" :size="32"/></div>
    </template>
  </CaptureStage>
  <aside>
    <div class="captureBody">
    <div class="captureTask" :data-phase="task.phase">
      <div class="ws-heading">
        <h2>{{ synced?'点云视图':completedJob?'采集结果':'采集设置' }}</h2>
        <strong id="taskPhase" role="status" :class="{waiting:synced&&!native&&!display}">
          {{ synced&&native?(task.rgbVerified?'建图完成':'导航地图已回传'):synced?cloudStatus:phaseLabel }}
        </strong>
      </div>
      <p v-if="note" id="taskNote" :class="{warning:ui.error||task.error||task.warning}" role="status" v-text="note"></p>
      <div v-if="rebuild" class="captureNote">
        <a :href="'./?rgb='+rebuild.job">查看重建真彩地图</a> · {{ rebuild.points.toLocaleString() }} 个原生点
      </div>
      <div v-else-if="task.rgb" class="captureNote">
        <a v-if="task.rgbVerified" :href="'./?rgb='+task.job">查看真彩地图</a>
        <span v-else>真彩已收 {{ task.rgbReceived||0 }} / {{ task.rgbFrames||0 }} 帧</span>
        <span v-if="task.rgbPoints"> · {{ task.rgbPoints.toLocaleString() }} 个原生点</span>
      </div>
        <p v-if="task.cameraClock" class="captureNote" title="相机时间加上该偏移量，得到雷达 IMU 时间">
          相机时间标定 · {{ task.cameraClock.initialized ? (task.cameraClock.offset_ns/1e6).toFixed(2)+' ms' : '等待运动初始化' }}
        </p>
        <p v-if="task.cleanup||synced&&task.algorithm" class="captureNote">{{[synced?task.algorithm:null,task.cleanup].filter(Boolean).join(' → ')}}</p>
      <progress id="taskProgress" aria-label="机载点云同步进度" :hidden="task.phase!=='syncing'" :value="task.size&&task.received?task.received/task.size:0" max="1"></progress>
      <template v-if="synced">
        <div class="resultTitle">
          <h3>本次建图</h3>
          <a id="taskMap" :href="'./?replay=latest#map/'+(staticMap?.id||task.id)">{{ native?'查看导航地图':'查看点云' }}</a>
        </div>
        <MapSave v-if="target" v-model="mapName" :saved="named" :busy="saving"
          :align-id="real&&target.phase==='ready'&&target.hasGrid!==false?target.id:undefined" @save="saveMap"/>
        <p v-if="saveError" class="saveError" role="alert">{{ saveError }}</p>
      </template>
      <div v-if="completedJob" class="rawResult">
        <div>原始录包<small>{{ recording?'机载与本机':'机载保留' }}{{ task.rawBytes?' · '+bagSize:'' }}</small></div>
        <a v-if="recording" :href="'./?replay=latest#view/'+recording">查看本机录包</a>
        <a v-else-if="standalone" href="http://127.0.0.1:8765/sensors/">在工作台同步</a>
        <Button variant="outline" size="sm" v-else class="ws-action" :disabled="copying||!device.connected" @click="syncRaw"><Download/>
          {{ copying?'正在同步并校验…':'同步到本机' }}
        </Button>
      </div>
      <p v-if="copyError" role="alert" class="saveError">{{ copyError }}</p>
      <template v-if="synced">
        <p v-if="resultNote" class="captureNote" role="status">{{ resultNote }}</p>
        <details class="captureDetail"><summary>采集详情</summary>
          <dl class="captureResults">
            <dt>三维点云</dt><dd>已回传{{ task.points?' · '+task.points.toLocaleString()+' 点':'' }}</dd>
            <dt>二维栅格</dt>
            <dd>
              <a v-if="result?.phase==='saved'" :href="'./?replay=latest#map/'+result.id">查看栅格</a>
              <span v-else-if="result?.id">{{ result.message || '尚未保存' }}</span>
              <template v-else>{{ task.grid?.pending?'待核对':'未生成' }}</template>
            </dd>
          </dl>
        </details>
      </template>
      <component :is="completedJob?'details':'div'" :class="{captureDetail:completedJob}">
        <summary v-if="completedJob">下次采集设置</summary>
        <CaptureSource v-model:duration="duration" v-model:build="build" :limit="task.limit" :manual-stop="task.manualStop" :live-mapping="task.liveMapping"
          v-model:clean-preview="cleanPreview" :cleanup-options="task.cleanupOptions"
          :locked="active||busy||saving||copying||!task.captureOptions"/>
      </component>
    </div>
    <CaptureMotion v-if="!standalone" :locked="active||busy||saving||copying" @changed="send('status')"/>
    <details v-if="!standalone&&!active" class="captureDetail archiveList" @toggle="listArchives">
      <summary>本机真彩地图</summary>
      <p v-if="archiveError||!archives.length">{{ archiveError||'暂无真彩存档' }}</p>
      <div v-for="item of archives" :key="item.job" class="rawResult">
        <span :title="item.rebuiltFrom?'原始录包 '+item.rebuiltFrom:item.job">
          {{ item.rebuiltFrom?'重建 · ':'' }}{{ new Date(item.updated*1000).toLocaleString() }}
          <small>{{ item.frames }} 帧 · {{ item.points.toLocaleString() }} 点</small>
        </span>
        <a v-if="item.verified||item.incomplete&&item.frames" :href="'./?rgb='+item.job">
          {{ item.verified?'打开':'查看未完整存档' }}
        </a>
        <span v-else>待续传</span>
      </div>
    </details>
    </div>
    <div class="taskActions" :data-phase="task.phase">
        <Button id="taskStart" :hidden="active||task.phase==='retry'||task.phase==='ready'" :disabled="!canStart" @click="send('start')"><ScanLine/>{{ liveMapping?'开始建图':'开始采集' }}</Button>
        <Button id="taskStop" :hidden="task.phase!=='recording'" :disabled="busy" @click="send('stop')"><Square/>{{ liveMapping&&!mappingFailed?'结束建图':'结束采集' }}</Button>
        <Button id="taskSync" :hidden="task.phase!=='retry'" :disabled="busy" @click="send('sync')"><RefreshCw/>重试点云回传</Button>
        <a v-if="standalone&&task.phase==='offline'" href="http://127.0.0.1:8765/sensors/">打开工作台</a>
    </div>
  </aside>
  <div class="captureQuality" aria-label="采集时长与质量">
    <span>时长 <b id="taskTime">{{ task.seconds==null?'—':Math.floor(task.seconds)+(task.manualStop&&!task.duration?'':' / '+(task.duration||task.limit||120))+' s' }}</b></span>
    <span v-if="task.cameraFrames!=null">相机 <b>{{ task.cameraFrames }} 帧</b></span>
    <span>点云帧数 <b id="taskFrames">{{ task.frames??'—' }}</b></span>
    <span>点云 <b>{{ rate('frames') }}</b></span>
    <span>IMU <b>{{ rate('imu') }}</b></span>
    <span v-if="task.points">地图点数 <b id="taskFree">{{ task.points.toLocaleString() }}</b></span>
    <span v-if="task.received!=null&&task.phase!=='synced'">已传输 <b>{{ size(task.received) }}</b></span>
    <span>数据量 <b id="taskSize">{{ size(task.size) }}</b></span>
  </div>
</section>
</template>

<style scoped>
.captureTask .ws-heading{gap:10px;align-items:center;border-bottom:1px solid var(--edge);padding-bottom:12px}
.captureTask .ws-heading #taskPhase{border-radius:7px;background:var(--field);padding:3px 8px;font-size:12px}
.captureTask .ws-heading #taskPhase::before{content:"";display:inline-block;width:6px;height:6px;margin-right:6px;vertical-align:2px;border-radius:50%;background:currentColor}
.captureTask .ws-heading h2{flex:none}
.captureTask #taskPhase{text-align:right;overflow-wrap:anywhere;font-variant-numeric:tabular-nums;font-size:13px;color:var(--muted)}
.captureTask[data-phase=synced] #taskPhase.waiting{color:var(--muted)}
.resultTitle{display:flex;align-items:center;justify-content:space-between;border-top:1px solid var(--edge);margin-top:14px;padding-top:14px}
.resultTitle h3{font-size:14px;font-weight:600;margin:0}
.resultTitle a{color:var(--brand)}
.captureTask :deep(.mapSaveRow){grid-template-columns:minmax(0,1fr) auto;gap:6px 8px;margin:10px 0 14px}
.captureTask :deep(.mapSaveRow label){grid-column:1/-1}
.odomLabel{position:absolute;top:54px;left:14px;color:var(--view-ink);background:var(--view-tool);border-radius:6px;padding:5px 8px;font-size:12px;pointer-events:none}
@container (max-width:480px){.odomLabel{top:76px;left:8px}}
.cloudIdle{color:#667a94}
.captureTask:is([data-phase=recording],[data-phase=synced]) #taskPhase{color:var(--positive)}
#taskDesk .captureTask #taskNote.warning,.captureTask:is([data-phase=failed],[data-phase=retry]) #taskPhase{color:var(--warning,#a33f12)}
#taskDesk #taskProgress{accent-color:var(--brand)}
.rawResult{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;font-size:13px;margin:12px 0 6px}
.rawResult small{display:block;color:var(--muted);font-size:12px;margin-top:3px;font-variant-numeric:tabular-nums}
.rawResult .ws-action{height:32px;font-size:13px}
.rawResult a{color:var(--accent,var(--brand))}
#taskDesk>aside{display:flex;flex-direction:column;background:var(--panel,#fff)}
.captureBody{min-height:0;overflow:auto;overscroll-behavior:contain;scrollbar-width:thin;flex:1}
.taskActions{margin:0 16px;padding:14px 0 16px;gap:8px 16px;flex:none;border-top:1px solid var(--edge)}
.taskActions:not(:has(button:not([hidden]),a)){display:none}
@media(max-width:700px){.captureBody{flex:auto}}
.taskActions :is(#taskStart,#taskStop,#taskSync){min-height:40px;border-radius:9px}
.captureQuality{font-size:13px}
.captureDetail{padding:0;border-top:1px solid var(--edge)}
.archiveList{margin:0 16px;font-size:13px}
.captureDetail summary{color:var(--ink);cursor:pointer;line-height:34px;list-style:none;display:flex;align-items:center;justify-content:space-between}
.captureDetail summary::after{content:"";width:6px;height:6px;border:solid var(--muted);border-width:0 1.5px 1.5px 0;transform:rotate(-45deg);margin-right:4px}
.captureDetail[open] summary::after{transform:rotate(45deg)}
.captureDetail summary:hover{color:var(--brand)}
.taskActions[data-phase=synced] #taskStart{flex:1;color:var(--ink);background:var(--field,#fff);border:1px solid var(--edge)}
.taskActions[data-phase=synced] #taskStart:enabled:hover{background:var(--tint);border-color:var(--brand)}
.taskActions[data-phase=synced] #taskStart:disabled{color:var(--muted);opacity:1;cursor:default}
#taskDesk p.captureNote{font-size:12px}
#taskDesk p.saveError{color:var(--warning,#a33f12)}
.captureQuality span{white-space:nowrap}
.captureQuality b{display:inline-block;min-width:4ch}
.captureResults{display:grid;grid-template-columns:1fr auto;gap:6px;margin:0 0 12px;color:var(--muted)}
.captureResults dd{margin:0;text-align:right}
.captureResults a,.taskActions a{color:var(--accent,var(--brand))}
.cloudHeights{position:absolute;bottom:14px;display:flex;align-items:center;gap:10px;
  padding:6px 12px;background:#0c111ad9;color:#c8d4e5;border-radius:7px;font-size:12px;font-variant-numeric:tabular-nums}
.cloudHeights{left:16px;pointer-events:none}
.cloudHeights i{width:clamp(60px,8vw,128px);height:6px;border-radius:3px}
@media(max-width:980px){.cloudHeights{display:none}}
</style>
