<script setup>
import {Layers, Map as MapIcon, RotateCcw, Plus, Minus} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
import {patrolMap,patrolGrid} from '../../app/workspaceRoutes.js'
import {computed,inject,shallowReactive,shallowRef,toRefs,onMounted,onBeforeUnmount,ref,watch,useTemplateRef} from 'vue'
import {useRouter} from 'vue-router'
import {SvgIcon,sensorRequest} from '../../app/workspace.js'
import {positions} from '../../perception/cloud/pcd.js'
import {renderer} from '../../shared/renderers/mapRenderer.js'
import {gridTrack,trackOccupancy} from '../viewer/surface.js'
import MapSave from './MapSave.vue'
import CumulativeCloud from '../../perception/cloud/CumulativeCloud.vue'

const dialog=useTemplateRef('dropDialog')
const side=useTemplateRef('mapSide')
const canvas=useTemplateRef('mapGrid')
const cloudHost=useTemplateRef('mapCloud')
const registered=shallowRef(null),registeredView=useTemplateRef('registeredView')
const activeViewer=()=>ui.dim===3&&registeredView.value?registeredView.value:view
const viewport=useTemplateRef('mapViewport')
const scale=useTemplateRef('mapScale')
const router=useRouter()
const bench=inject('bench')
const props=defineProps({hash:String})
const showStatic=ref(true)
const resultId=ref('')
const real=computed(()=>bench.env==='real')
const track=ref(true),cut=ref(false),scaleLabel=ref(''),loading=ref(false)
const go=path=>router.push({query:router.currentRoute.value.query,hash:'#'+path})
const request=(url,payload)=>sensorRequest(url,payload,payload?.op==='save'?120000:15000,
  url.startsWith('./maps/cloud?')||url.startsWith('./maps/static?')?positions:undefined)
const fmt=n=>n.toLocaleString('zh-CN')
const date=s=>new Date(s).toLocaleString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'})
const ui=shallowReactive({
  mode:'view',dim:2,job:{phase:'idle'},catalog:[],grid:null,hasCloud:false,
  name:'',choice:'',pending:null,error:'',busy:''
})
let view,sequence=0,reading=false,activeKey='',loaded='',timer,visible=false
const startPose=ref('auto'),initialPose=ref(['','',''])
const surveyKind=ref('extend'),surveySeconds=ref(10),radius=ref(3)
const survey=computed(()=>ui.mode==='survey')
const surveyTitle=kind=>kind==='patch'?'局部补扫':'继续建图'
const titles={survey:'原厂点云建图',view:'地图信息'}
const labels={running:'建图中',stopping:'结束中',error:'已中断'}
const viewMode=computed(()=>ui.mode==='view')
const own=computed(()=>ui.mode===ui.job.mode&&
  (!survey.value||ui.job.parent===ui.choice)&&
  (ui.job.phase!=='saved'||ui.job.id===resultId.value))
const completed=computed(()=>own.value&&ui.job.phase==='saved')
const showMap=computed(()=>viewMode.value||completed.value)
const locked=computed(()=>['running','stopping','ready'].includes(ui.job.phase))
const other=computed(()=>locked.value&&!own.value)
const running=computed(()=>own.value&&['running','stopping'].includes(ui.job.phase))
const saved=computed(()=>ui.catalog.find(m=>m.id===ui.choice))
const pcd=computed(()=>viewMode.value&&(saved.value?.mode==='pcd'||saved.value?.hasGrid===false))
const data=computed(()=>viewMode.value?saved.value:own.value?ui.job:null)
const nativeJob=ref('')
watch(()=>saved.value?.pcd||saved.value?.id,async(key,_,cleanup)=>{
  nativeJob.value=''
  if(!/^pcd-[a-f0-9]{64}$/.test(key))return
  const request=new AbortController()
  cleanup(()=>request.abort())
  try{
    const response=await fetch('/api/capture/livo/'+key,{signal:request.signal})
    if(!response.ok)return
    const index=await response.json()
    if(!request.signal.aborted&&index.rgbVerified)nativeJob.value=index.job
  }catch{ /* Navigation maps and their source RGB are independently available. */ }
},{immediate:true})
const staticView=computed(()=>!!data.value?.staticPoints&&showStatic.value&&ui.dim===3)
const jobTime=ref(0)
function updateTime(job){
  const started=Date.parse(job.started_at)
  const elapsed=((Date.parse(job.finished_at)||Date.now())-started)/1000
  jobTime.value=Number.isFinite(elapsed)?Math.max(0,Math.floor(elapsed)):0
}
const originalBag=computed(()=>data.value?.dataset||(data.value?.mode==='offline'&&data.value.source))
const message=computed(()=>{
  const d=data.value
  const gap=d?.total<d?.original?'雷达时间不连续，选用最长连续段 '+d.total+' 帧。':''
  return ui.error||d?.message||(viewMode.value?d?.planReason:'')||gap
})
const stats=computed(()=>{
  const d=data.value,{grid}=ui,rows=[]
  if(d?.timing?.cloud&&d.timing.imu){
    rows.push(['clock','点云最大间隔',d.timing.cloud.max_ms+' ms'],['clock','IMU 最大间隔',d.timing.imu.max_ms+' ms'],
      ['pulse','点云新增滞后',d.timing.cloud.lag_ms+' ms'])
  }
  if(viewMode.value&&d?.algorithm)rows.push(['layers','建图算法',d.params?.pipeline||d.algorithm])
  if(d?.mode==='survey'&&(viewMode.value||d.phase==='ready')){
    if(grid?.track?.length)rows.push(['map','首帧位置 (m)',grid.track[0].map(x=>x.toFixed(2)).join(', ')])
    if(d.score!=null)rows.push(['pulse','配准得分',fmt(d.score)])
    rows.push(['pulse','备选位置得分',d.alternative==null?'无':fmt(d.alternative)])
    if(d.observedCells!=null)rows.push(['grid','本次观测栅格',fmt(d.observedCells)+' 格'])
  }
  if(d?.remote)rows.push(['chip','机载原件',d.remote])
  if(d?.parent&&d.revision)rows.push(['layers','地图版本','第 '+d.revision+' 版'])
  if(d?.record_result)rows.push(['pulse','录包点云 / IMU',fmt(d.record_result.clouds)+' / '+fmt(d.record_result.imu)])
  if(d?.record_result?.dropped)rows.push(['warning','队列丢弃',fmt(d.record_result.dropped)])
  if(pcd.value){
    rows.push(['data','格式',d.format||'PCD'])
    if(ui.hasCloud)rows.push(['scan','点云数量',fmt(d.points)])
  }
  if(viewMode.value&&d?.source)rows.push(['data','来源',d.mode==='survey'?'原厂去畸变点云':d.mode==='onboard'?'机载录制':d.mode==='offline'?'本地录包':({bridge:'本地 DDS 桥',wifi:'无线 DDS',wired:'有线 DDS'})[d.source]])
  if(d?.frames){
    if(viewMode.value)rows.push(['layers','融合帧数',fmt(d?.frames||0)+(d?.original?' / '+d.original:'')])
    rows.push(['scan','点云数量',fmt(d?.points||0)])
  }
  if(grid){
    rows.push(['grid','已观测面积',((grid.cells.free+grid.cells.occupied)*grid.resolution**2).toFixed(2)+' m²'])
    rows.push(['map','栅格尺寸',grid.width+' × '+grid.height])
    const samples=trackOccupancy(grid)
    if(samples)rows.push([samples.occupied?'warning':'grid','落在占据格的轨迹点',fmt(samples.occupied)+' / '+fmt(samples.inside)])
    if(viewMode.value&&d?.rmse!=null)rows.push(['pulse','末帧配准误差',(d.rmse*100).toFixed(1)+' cm'])
  }
  if(d?.created)rows.push(['clock','保存时间',date(d.created)])
  return rows
})
const current=()=>viewMode.value?ui.choice:own.value&&ui.job.frames?ui.job.id:''
const fail=e=>{ui.error=e.message||'服务未响应'}
function dimension(dim){
  ui.dim=dim;ui.pending=null;loaded='';ui.error=''
  view.dimension(dim)
  preview()
}
async function preview(){
  if(!visible)return
  const id=current()
  if(pcd.value&&ui.dim!==3)return dimension(3)
  if(viewMode.value&&saved.value?.hasCloud===false&&ui.dim!==2)return dimension(2)
  const cleaned=staticView.value
  const key=id+':'+(viewMode.value?0:ui.job.frames)+':'+ui.dim+':'+cleaned
  if(activeKey!==id||(!id&&registered.value)){
    registered.value=null
    activeKey=id;loaded='';ui.grid=null;ui.hasCloud=false;ui.pending=null
    view.setGrid(null)
  }
  if(!id||ui.pending||key===loaded)return
  const ticket=ui.pending=Symbol(key)
  const query='?id='+encodeURIComponent(id)
  try{
    const [grid,xyz]=await Promise.all([pcd.value?null:request('./maps/grid'+query),ui.dim===3?request((cleaned?'./maps/static':'./maps/cloud')+query):null])
    if(ui.pending!==ticket||current()!==id)return
    ui.grid=grid
    view.setGrid(grid)
    // Only the Orin sync store uses pcd-<SHA256>. Imported PCD/PLY files
    // and levelled maps have their own coordinate systems.
    if(cleaned&&xyz){
      registered.value={xyz,step:data.value.staticStep,cameraInit:false}
      ui.hasCloud=true
    }else if(xyz&&pcd.value&&saved.value.mode==='pcd'&&/^pcd-[0-9a-f]{64}$/.test(id)){
      registered.value={xyz,cameraInit:true}
    }else if(xyz&&grid){
      registered.value={xyz,cameraInit:false}
    }else if(xyz){registered.value=null;view.renderCloud(xyz)}
    if(pcd.value){saved.value.points=xyz.length/3;ui.hasCloud=true}
    loaded=key
  }catch(e){
    if(ui.pending===ticket)fail(e)
  }finally{
    if(ui.pending===ticket)ui.pending=null
  }
}
async function tick(){
  if(!visible||ui.busy||reading||document.hidden)return
  reading=true
  const token=sequence
  try{
    const next=await request('./maps/status')
    if(token!==sequence||ui.busy||!visible)return
    if(viewMode.value&&loaded&&!ui.pending&&next.phase===ui.job.phase&&next.id===ui.job.id)return
    if(viewMode.value&&real.value&&saved.value&&next.mode==='survey'&&next.parent===ui.choice&&['running','stopping','ready'].includes(next.phase)){
      openSurvey(next)
    }
    if(next.mode===ui.mode&&['running','stopping','ready'].includes(next.phase)){
      resultId.value=next.id
    }
    ui.job=next
    updateTime(next)
    if(next.name&&(running.value||completed.value))ui.name=next.name
    await preview()
  }catch(e){if(token===sequence)fail(e)}
  finally{reading=false}
}
function openSurvey(job){
  ui.mode='survey'
  ui.name=saved.value.name.slice(0,42)+' · '+surveyTitle(job.kind)
  ui.dim=2
  view.dimension(2)
  side.value.scrollTop=0
}
async function action(op){
  const startingSurvey=op==='survey'
  if(startingSurvey&&(!real.value||!viewMode.value||!saved.value?.surveyAvailable||locked.value))return
  if(ui.busy||(!startingSurvey&&!own.value))return
  ui.busy=op;ui.error=''
  const token=++sequence
  try{
    const job=await request('./maps/action',startingSurvey?{
      op,id:ui.choice,kind:surveyKind.value,seconds:surveySeconds.value,
      samePose:startPose.value==='last'||undefined,
      initialPose:startPose.value==='manual'?[initialPose.value[0],initialPose.value[1],initialPose.value[2]*Math.PI/180]:undefined,
      radius:surveyKind.value==='patch'?radius.value:undefined
    }:{op,id:ui.job.id,
      parent:op==='save'?ui.job.parent:'',name:ui.name.trim()})
    if(token!==sequence)return
    if(startingSurvey)openSurvey(job)
    if(survey.value&&op==='discard')ui.mode='view'
    ui.job=job
    resultId.value=job.id||''
    updateTime(job)
    if(op==='save'){
      ui.name=job.name
      ui.catalog=[job,...ui.catalog.filter(m=>m.id!==job.id)]
      loaded=''
    }
    if(survey.value&&op==='save')go('map/'+job.id)
    else await preview()
  }catch(e){if(token===sequence)fail(e)}
  finally{ui.busy=''}
}
function discard(){
  dialog.value.returnValue=''
  dialog.value.showModal()
}
function pause(){
  visible=false
  ui.pending=null
  clearInterval(timer)
  sequence++
}
async function showPage(hash){
  const [,id]=hash.split('/')
  const token=++sequence
  startPose.value='auto'
  initialPose.value=['','','']
  resultId.value=''
  showStatic.value=true
  visible=true;loaded='';activeKey='';registered.value=null;loading.value=true
  const previous=ui.mode
  Object.assign(ui,{error:'',pending:null,grid:null,hasCloud:false,mode:'view'})
  if(previous!==ui.mode)ui.dim=2
  view.setGrid(null)
  view.dimension(ui.dim)
  clearInterval(timer)
  try{
    const maps=await request('./maps/list')
    if(token!==sequence)return
    ui.catalog=maps
    if(id){
      ui.choice=maps.some(m=>m.id===id)?id:''
      if(!ui.choice)ui.error='所选地图已不可用，请重新选择。'
    }else{
      ui.choice=maps.find(m=>m.id===ui.choice)?.id||maps[0]?.id||''
    }
    if(saved.value?.staticPoints){
      ui.dim=3
      view.dimension(3)
    }
    side.value.scrollTop=0
    await tick()
    if(visible&&token===sequence)await preview()
  }catch(e){if(token===sequence)fail(e)}
  finally{
    if(visible&&token===sequence){
      loading.value=false
      timer=setInterval(tick,650)
    }
  }
}

const {dim,job,catalog,grid,hasCloud,name,choice,error,busy}=toRefs(ui)
const ready=computed(()=>own.value&&ui.job.phase==='ready')
const title=computed(()=>ready.value||completed.value?'建图完成':titles[ui.mode])
const detailStats=computed(()=>stats.value.length)
const requests={survey:'正在提交',stop:'正在请求停止',discard:'正在放弃预览'}
const status=computed(()=>requests[ui.busy]|| (viewMode.value?other.value?'建图任务':'':!own.value?'':labels[ui.job.phase]||''))
const hasMap=computed(()=>!!ui.grid||ui.hasCloud)
const empty=computed(()=>{
  if(hasMap.value)return ''
  if(loading.value)return '正在加载…'
  if(ui.pending)return '正在加载地图…'
  if(viewMode.value)return ui.error?'无法读取地图':'暂无地图'
  if(other.value)return '另一项建图任务尚未结束'
  if(own.value&&ui.job.phase==='error')return '任务已中断'
  if(survey.value&&running.value&&!ui.job.frames)return '正在采集与配准原厂点云…'
  return running.value?'正在融合点云…':'等待原厂点云'
})
const dimensions=computed(()=>ui.grid?(ui.grid.width*ui.grid.resolution).toFixed(2)+' × '+
  (ui.grid.height*ui.grid.resolution).toFixed(2)+' m　·　'+ui.grid.resolution*100+' cm / 格':'')
const exportUrl=computed(()=>'./maps/export?id='+encodeURIComponent(ui.choice))
function onDrop(event){
  if(event.target.returnValue==='drop')action('discard')
}
onMounted(()=>{
  view=renderer(scaleLabel,cut,{canvas:canvas.value,cloud:cloudHost.value,viewport:viewport.value,scale:scale.value})
  watch(cut,view.clip)
  watch(track,view.track)
  watch([()=>props.hash,real],([hash])=>showPage(hash),{immediate:true})
})
onBeforeUnmount(()=>{
  pause()
  view.dispose()
})
</script>

<template>
<div id="mapDesk" :class="{three:dim===3,building:!viewMode}">
  <div ref="mapViewport" id="mapViewport">
    <canvas ref="mapGrid" id="mapGrid" :hidden="dim!==2" aria-label="二维栅格地图"></canvas>
    <div id="mapCloud" :hidden="dim!==3">
      <div ref="mapCloud" class="mapScene" :hidden="!!registered"></div>
      <CumulativeCloud v-if="registered" ref="registeredView" :frame="registered" :key="activeKey" :track="track&&!staticView?gridTrack(grid,3):undefined" external-reset/>
    </div>
    <div class="map-caption" v-if="viewMode&&hasMap"><b id="mapCaption" v-text="saved?.name"></b><span id="mapBadge" v-text="dim===2?'二维栅格':staticView?'静态体素':'三维点云'"></span></div>
    <div id="mapEmpty" v-if="empty" role="status">
      <SvgIcon :name="error?'warning':'map'" :size="28"/>
      {{ empty }}
    </div>
    <div ref="mapScale" id="mapScale" v-text="scaleLabel"></div>
    <Button variant="ghost" size="sm" id="mapCut" :hidden="!!registered||dim!==3||!(grid||hasCloud)" :aria-pressed="cut" @click="cut=!cut" title="隐藏 1.6 米以上的点云">隐藏顶面</Button>
    <div v-if="hasMap" class="ws-switch" id="dimensions" role="group" aria-label="地图维度">
      <Button variant="ghost" size="sm" data-dim="2" :aria-pressed="dim===2" @click="dimension(2)" :disabled="pcd"><MapIcon/>2D</Button>
      <Button variant="ghost" size="sm" data-dim="3" :disabled="viewMode&&saved?.hasCloud===false" :aria-pressed="dim===3" @click="dimension(3)"><Layers/>3D</Button>
    </div>
    <div v-if="hasMap" id="mapZoom" class="stage-zoom" role="group" aria-label="地图视角">
      <Button variant="ghost" size="icon-sm" v-if="!staticView&&gridTrack(grid,dim).length" class="ws-tool" aria-label="雷达轨迹" title="雷达轨迹"
        :aria-pressed="track" @click="track=!track"><SvgIcon name="trail" :size="18"/></Button>
      <Button variant="ghost" size="icon-sm" class="ws-tool" aria-label="放大地图" title="放大地图" @click="activeViewer().zoom(.8)"><Plus/></Button>
      <Button variant="ghost" size="icon-sm" class="ws-tool" aria-label="缩小地图" title="缩小地图" @click="activeViewer().zoom(1.25)"><Minus/></Button>
      <Button variant="ghost" size="icon-sm" class="ws-tool" aria-label="重置视角" title="重置视角" @click="activeViewer().reset()"><RotateCcw/></Button>
    </div>
  </div>
  <aside ref="mapSide" id="mapSide">
    <div class="mapSettings">
      <div class="ws-heading"><h2 id="mapTitle" v-text="title"></h2><span id="taskState" role="status" :data-phase="own&&!busy?job.phase:null" v-text="status"></span></div>
      <MapSave v-if="ready||completed" v-model="name" :saved="completed" :busy="busy==='save'"
        @save="action('save')"/>
      <div v-if="data?.staticPoints" class="static-choice">
        <strong>静态体素 · {{fmt(data.staticPoints)}} 格</strong>
        <div class="ws-switch">
          <Button variant="ghost" size="sm" :aria-pressed="staticView" @click="showStatic=true;dimension(3)">静态体素</Button>
          <Button variant="ghost" size="sm" :aria-pressed="dim===3&&!showStatic" @click="showStatic=false;dimension(3)">原始点云</Button>
        </div>
        <small>DUFOMap · 5 cm · dₚ = 1 · SOR</small>
      </div>
      <div id="mapSaved" :hidden="!viewMode">
        <label for="mapChoice">已保存的地图</label><select id="mapChoice" :disabled="!!busy" :value="choice" @change="go('map/'+$event.target.value)">
          <option v-if="!choice" value="" disabled>选择地图</option>
          <option v-for="item in catalog" :key="item.id" :value="item.id">{{ item.name }}</option>
        </select>
      </div>
      <form v-if="viewMode&&real&&saved?.surveyAvailable&&grid&&!locked" id="surveyForm" @submit.prevent="action('survey')">
        <label for="surveyKind">原厂点云 + RTAB-Map · 实验</label>
        <div class="map-field">
          <select id="surveyKind" v-model="surveyKind" :disabled="!!busy">
            <option value="extend">继续建图</option>
            <option value="patch">局部补扫</option>
          </select>
          <Button type="submit" size="sm" :disabled="!!busy||surveyKind==='patch'&&!(radius>0)">{{ busy?'提交中…':'开始采集' }}</Button>
        </div>
        <div class="map-field">
          <label for="surveySeconds">采集时长</label>
          <input id="surveySeconds" v-model.number="surveySeconds" type="number" required min="5" max="120" :disabled="!!busy">秒
        </div>
        <div v-if="surveyKind==='patch'" class="map-field">
          <label for="surveyRadius">补扫半径</label>
          <input id="surveyRadius" v-model.number="radius" type="number" step="any" min="0" required :disabled="!!busy">米
        </div>
        <div class="map-field">
          <label for="surveyStart">定位初值</label>
          <select id="surveyStart" v-model="startPose" :disabled="!!busy">
            <option value="auto">自动匹配底图</option>
            <option v-if="saved.mode==='survey'" value="last">上次结束位置和朝向</option>
            <option value="manual">手动指定</option>
          </select>
        </div>
        <template v-if="startPose==='manual'">
          <div v-for="(label,i) in ['雷达 X (m)','雷达 Y (m)','朝向 (°)']" :key="i" class="map-field">
            <label :for="'surveyPose'+i">{{ label }}</label>
            <input :id="'surveyPose'+i" v-model.number="initialPose[i]" type="number" step="any" required :disabled="!!busy">
          </div>
          <p class="map-pair">使用底图坐标，朝向从 +X 逆时针计算。</p>
        </template>
        <p class="map-pair">{{ surveyKind==='patch'?'仅更新首帧雷达周围圈内区域。':'' }}仅采集，不控制移动。另存为新版。</p>
      </form>
      <p v-if="survey&&own">{{ surveyTitle(job.kind) }} · {{ saved?.name }} · 另存新版本</p>
      <p v-if="survey&&ready">保存前核对雷达和墙体对齐情况</p>
      <dl id="mapResults" v-if="originalBag&&viewMode">
        <dt>原始录包</dt>
        <dd><a :href="'#view/'+originalBag" :title="originalBag">查看录包</a></dd>
        <template v-if="viewMode&&grid">
          <dt>三维点云</dt>
          <dd><Button variant="outline" size="sm" :disabled="saved?.hasCloud===false" @click="dimension(3)">{{ saved?.hasCloud===false?'未保存':'查看点云' }}</Button></dd>
          <dt>导航栅格</dt>
          <dd><Button variant="outline" size="sm" @click="dimension(2)">查看栅格</Button></dd>
        </template>
      </dl>
      <div v-if="detailStats||data?.parent">
        <div id="mapStats" v-if="detailStats" class="reading-list">
          <div v-for="[key,label,value] in stats" :key="label"><svg-icon :name="key"></svg-icon>{{ label }}<b>{{ value }}</b></div>
        </div>
        <a v-if="viewMode&&data?.parent" :href="'#map/'+data.parent">查看上一版</a>
      </div>
      <div id="mapMessage" v-text="message" role="status"></div>
    </div>
    <div id="mapActions">
      <Button variant="outline" size="sm" v-if="running" id="mapEnd" :disabled="!!busy||job.phase==='stopping'" @click="action('stop')">停止并放弃</Button>
      <Button variant="outline" size="sm" v-if="survey&&!locked" @click="showPage(props.hash)">返回底图</Button>
      <Button variant="outline" size="sm" v-if="ready" id="mapDiscard" :disabled="!!busy" @click="discard">放弃预览</Button>
      <Button variant="outline" size="sm" v-if="other&&real&&job.mode==='survey'" id="mapResume" @click="go('map/'+job.parent)">返回建图任务</Button>
      <a v-if="viewMode&&grid&&real&&patrolGrid(data)"
         id="mapPatrol" :href="patrolMap(bench.links,data.id)" class="map-primary">在机载巡检中打开</a>
      <a v-if="viewMode&&nativeJob" :href="'./?rgb='+nativeJob">查看真彩地图</a>
      <a v-if="viewMode" :href="bench.links.replay">管理地图</a>
      <a id="mapExport" v-if="viewMode&&(grid||hasCloud)" :href="exportUrl" v-text="pcd?'下载 '+(saved?.format||'PCD'):'导出地图'" download></a>
    </div>
  </aside>
  <div id="mapBottom">
    <div v-if="survey&&own" id="mapProgress" aria-label="建图进度">
      <span>时长 <b>{{ jobTime }} s</b></span>
      <span v-if="job.frames">已融合 <b>{{ fmt(job.frames) }} 帧</b></span>
      <progress v-if="running" aria-label="正在采集与配准"></progress>
    </div>
    <div id="mapLegend" v-if="viewMode"><span>障碍物</span><span>空闲</span><span>未知</span><span id="trackKey" :hidden="!track||!gridTrack(grid,dim).length">雷达轨迹</span></div>
    <span id="mapSize" v-text="dimensions"></span>
  </div>
  <dialog ref="dropDialog" id="dropDialog" @close="onDrop" class="ws-modal" aria-labelledby="dropTitle"><h2 id="dropTitle">放弃未保存的地图？</h2><form method="dialog"><Button type="submit" variant="outline" size="sm" value="cancel">取消</Button><Button type="submit" variant="outline" size="sm" value="drop">放弃预览</Button></form></dialog>
</div>
</template>

<style scoped>
#surveyForm{border-top:1px solid var(--edge);margin-top:14px;font-size:13px}
#surveyForm button{height:32px;padding:0 14px;border-radius:7px;background:var(--brand);color:white;border:0}
#surveyForm button:disabled{opacity:.5}
#surveyForm .map-pair{line-height:1.5}
</style>

<style scoped>
.static-choice{display:grid;gap:8px;margin:12px 0}
.static-choice small{color:var(--muted)}
#mapDesk .mapSettings .ws-heading{padding-bottom:12px;border-bottom:1px solid var(--edge);align-items:center;gap:10px}
#mapSide #taskState{font-size:12px;background:var(--field);padding:3px 8px;border-radius:6px;overflow-wrap:anywhere}
#mapDesk #dimensions{padding:3px;border-radius:10px;background:var(--panel);border:1px solid var(--edge)}
#mapDesk #dimensions button{color:var(--muted);height:30px;gap:5px;padding:0 8px;border-radius:7px}
#mapDesk #dimensions button[aria-pressed=true]{color:var(--accent);background:var(--tint)}
#mapDesk .map-caption{max-width:calc(100% - 190px);border-radius:9px}
#mapDesk #mapZoom{border-radius:10px}
#mapDesk #mapZoom button{border-radius:6px}
.static-choice .ws-switch{width:fit-content}
</style>
