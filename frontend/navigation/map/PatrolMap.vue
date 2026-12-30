<script setup>
import {computed,nextTick,onMounted,reactive,ref,shallowRef,watch,watchEffect} from 'vue'
import {chart,onboardGrid} from '../../shared/renderers/map.js'
import {routeProgress,waypoint} from '../patrol/patrol.js'
import {useRoutePreview} from './routePreview.js'
import RouteOverlay from './RouteOverlay.vue'
import LocalPlanner from './LocalPlanner.vue'
import PatrolCamera from './PatrolCamera.vue'
import LocalLayers from './LocalLayers.vue'
import {SvgIcon} from '../../app/workspace.js'
import {useDevice} from '../../communication/device/device'
import CameraPane from '../../shared/components/CameraPane.vue'
import ViewDeck from '../../shared/components/ViewDeck.vue'
import {Scan} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
import MapTools from './MapTools.vue'
import {useStructure} from './useStructure.js'
import PatrolCloud from './PatrolCloud.vue'

const props=defineProps(['readonly','batch','routePreview','picking','library','grid','state','route','pose','path','locked','task','selected','cloudMap','previewOrtho'])
const visible=ref([])
const mapVisible=computed(()=>visible.value.includes('global')||visible.value.includes('cloud'))
const stops=computed(()=>props.routePreview?.markers.map(editorPoint)??(props.task?.waypoints||props.route.map(editorPoint)))
const progress=computed(()=>routeProgress(props.task||{}))
const emit=defineEmits(['pick','select','edit'])
const canvas=ref(null),markers=shallowRef([])
const {frame,error,retry,structure}=useStructure(props)
const map=computed(()=>onboardGrid(props.grid))
const ortho=shallowRef(null)
const showOrtho=ref(false)
watch(()=>props.grid,async(grid,_,cleanup)=>{
  ortho.value=null
  showOrtho.value=false
  if(!/^[a-f0-9]{64}$/.test(grid?.version))return
  const controller=new AbortController()
  cleanup(()=>{controller.abort();ortho.value?.close()})
  try{
    const response=await fetch('/api/orthophoto/'+grid.version,{signal:controller.signal})
    if(response.status!==200)return
    const image=await createImageBitmap(await response.blob())
    if(controller.signal.aborted||image.width*grid.height!==image.height*grid.width){
      image.close()
      return
    }
    ortho.value=image
    showOrtho.value=!!props.previewOrtho
    if(showOrtho.value)deck.value?.focusView('global')
  }catch(e){if(!controller.signal.aborted)console.warn('正射影像读取失败',e)}
},{immediate:true})
const adding=computed(()=>!props.locked&&props.picking)
const ui=reactive({get tool(){return adding.value?'pick':'pan'},cursor:''})
const deck=ref(null),overlay=ref(null)
defineExpose({dismiss:()=>overlay.value?.dismiss(),contains:xy=>map.value.contains(xy),startPick(){
  if(!mapVisible.value)deck.value.reveal('global')
},orient(){
  deck.value.reveal('global')
  nextTick(()=>overlay.value?.orient())
}})
const placement=ref(null)
const options=reactive({maxZoom:8,markers:(points,preview)=>{markers.value=points;placement.value=preview}})
const {paths,status,replan}=useRoutePreview(props,computed(()=>props.library&&!props.routePreview?[]:stops.value))
const planner=computed(()=>{
 const view=props.state?.connected?props.state.localView:null
 return view?.planner || (view?.fan?'MPPI':'')
})
const layers=shallowRef({plan:true})
const device=useDevice()
const local=ref(null)
const previewPaths=computed(()=>layers.value.plan?paths.value:[])
const views=computed(()=>[
 {id:'global',label:'全局规划'},
 {id:'local',label:'局部规划'},
 ...(props.cloudMap?[{id:'cloud',label:'全局点云'}]:[]),
 {id:'camera',label:'前置相机'},
 {id:'external',label:'外接相机',hidden:true}
])
let mapper
const hover=shallowRef(null)
const measurement=computed(()=>hover.value&&!showOrtho.value&&layers.value.structure&&layers.value.objects
  ?structure.value?.measure(hover.value):'')
function inspect(event){
  hover.value=event.buttons||adding.value?null:mapper.meter([event.offsetX,event.offsetY])
}

function pick([x,y,a]){
  if(!adding.value||!map.value.contains([x,y]))return
  emit('pick',+x.toFixed(3),+y.toFixed(3),a==null?null:Math.round(a*180/Math.PI))
}
function editorPoint([x,y,yaw]){
  if(!Number.isFinite(x)||!Number.isFinite(y))return null
  return waypoint([x,y,Number.isFinite(yaw)?yaw:null])
}
onMounted(()=>{
  mapper=chart(canvas.value,ui,options,pick)
  watchEffect(()=>{
    if(!visible.value.includes('global'))return
    const {pose,path,locked}=props
    const {visited,active}=progress.value
    mapper.update({showObjects:layers.value.objects,ortho:showOrtho.value&&ortho.value,structure:!showOrtho.value&&layers.value.structure&&structure.value,map:map.value,pose,previewPaths:previewPaths.value,path:layers.value.plan?path:[],localView:layers.value,completed:visited,waypoint_index:active},
      null,stops.value,!locked,!locked||!!props.routePreview)
  })
})
</script>

<template>
 <ViewDeck ref="deck" storage-key="patrol" :views="views" default-layout="main" toolbar="#plannerLayout"
   @visibility-change="visible=$event">
  <template #global>
    <div class="viewport" :class="{selecting:batch?.ids}" @pointerdown.capture="$event.target===canvas&&overlay?.beginBox($event)">
     <canvas ref="canvas" @pointermove="inspect" @pointerleave="hover=null" @wheel="hover=null" @pointerdown="!adding&&overlay?.dismiss()" :data-tool="locked?'pan':ui.tool" :data-grid-width="grid.width" :data-grid-height="grid.height"
       :aria-label="adding?'点击地图添加巡检点，拖动设置朝向，滚轮缩放':'巡检地图，拖动平移，滚轮缩放'"/>
     <RouteOverlay :bottom-inset="82" v-if="routePreview" :hide-links="true" :markers="markers" :route="routePreview.markers" :selected="routePreview.selected"/>
     <RouteOverlay
       :bottom-inset="82" :batch="batch" :catalog="library&&selected<0" :hide-links="true" ref="overlay" :placement="placement" v-else-if="!locked" :markers="markers" :route="route" :selected="selected"
       :editable="!locked&&!readonly" :project-back="point=>mapper.meter(point)" :contains="map.contains"
       @select="emit('select',$event)" @edit="(i,patch)=>emit('edit',i,patch)"/>
     <LocalLayers v-model:showOrtho="showOrtho" :ortho="!!ortho" :structured="!!structure&&!showOrtho" :objects="!!structure?.objects" :planner="planner" :state="state" @update="layers=$event"/>
     <span class="cursor">{{measurement||ui.cursor}}</span>
    </div>
  </template>
  <template #cloud="{visible:shown}">
    <div class="viewport">
     <PatrolCloud :previewing="!!routePreview" :preview-paths="previewPaths" :key="cloudMap.id" :id="cloudMap.id" :frame="frame" :error="error" @retry="retry++"
       :visible="shown" :stops="stops" :progress="progress" :selected="routePreview?.selected??selected"
       :pose="pose" :localization="state?.runtime?.localization" :path="layers.plan?path:[]" :locked="locked" :adding="adding"
       @select="emit('select',$event)" @pick="pick"/>
    </div>
  </template>
  <template #cloud-tools><div id="patrolCloudTools"></div></template>
  <template #global-tools>
   <MapTools zoom-only @magnify="mapper.magnify($event)" @fit="mapper.fit()">
    <Button v-if="stops.length>1" size="icon-sm" variant="ghost" title="显示全部站点" aria-label="显示全部站点" @click="mapper.fitStops()"><Scan/></Button>
   </MapTools>
  </template>
  <template #local="{visible}">
   <LocalPlanner ref="local" :visible="visible" :planner="planner" :state="state" :layers="layers" :pose="pose" :path="layers.plan?path:[]"/>
  </template>
  <template #local-tools>
   <button v-if="layers.cylinders" type="button" @click="local?.sideView()">侧视</button>
   <button type="button" title="视角复位" aria-label="视角复位" @click="local?.reset()"><SvgIcon name="reset"/></button>
  </template>
  <template #camera="{visible}">
   <CameraPane bare :connected="device.connected&&visible"/>
  </template>
  <template #external="{visible}">
   <PatrolCamera :visible="visible"/>
  </template>
 </ViewDeck>
 <Teleport defer to="#plannerLayout">
  <span v-if="mapVisible&&!locked&&(!library||routePreview)&&layers.plan&&(status||state?.pathPreview&&state.available&&stops.length>1)" class="viewTools">
   <span v-if="status" class="previewStatus" role="status" :title="status">{{status}}</span>
   <button v-if="state?.pathPreview&&state.available&&stops.length>1" type="button"
     title="重新规划点位间路径" aria-label="重新规划点位间路径" @click="replan"><SvgIcon name="reset"/></button>
  </span>
 </Teleport>
</template>

<style scoped>
.previewStatus{max-width:20em;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:12px}
.mapZoom{position:static;flex-direction:row;gap:6px;border:none;padding:0;background:none;box-shadow:none}
.mapZoom :deep(button){padding:0;font-size:17px}
#patrolCloudTools,#patrolCloudTools :deep(.cloudViews){display:contents}
.selecting canvas{cursor:crosshair!important}
.viewport{container-type:size;position:relative;overflow:hidden;min-width:0;min-height:0;background:var(--view-bg)}
canvas{position:absolute;inset:0;width:100%;height:100%;touch-action:none;cursor:crosshair}
canvas[data-tool=pan]{cursor:grab}
canvas[data-tool=pan]:active{cursor:grabbing}
.cursor{position:absolute;bottom:12px;left:12px;color:var(--view-muted);font:12px monospace;pointer-events:none}
</style>
