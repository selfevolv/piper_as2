<script setup>
import Switch from '../../shared/ui/Switch.vue'
import Button from '../../shared/ui/Button.vue'
import {shallowReactive,shallowRef,useTemplateRef,useSlots,watch} from 'vue'
import {onClickOutside} from '@vueuse/core'
import {lidar} from '../../shared/renderers/scene.js'
import {displayTrack,projectTrack} from './cloudTrack.js'
import {SvgIcon,paths} from '../../app/workspace.js'

// AS2 registered previews and the final FAST-LIO PCD share camera_init.
// The frame's cell size only determines whether to paint boxes or points.
const props=defineProps({frame:Object,robotView:Object,externalReset:Boolean,capture:Boolean,status:String,track:Array,toolbar:String,paused:Boolean,decoration:Object})
const host=useTemplateRef('host')
const menu=useTemplateRef('menu')
const view=shallowReactive({min:0,max:0,cut:null,roof:false,inside:false,blocked:false})
const slots=useSlots(),projection=shallowRef(null)
function project(camera,width,height){
  if(slots.overlay)projection.value={camera,width,height}
}
const overlay=shallowRef({})
const tools=shallowReactive({
  enhanced:true,flat:false,cloud:true,grid:true,follow:false,trail:true,robot:true,layers:false,track:[],
  project(camera,width,height){overlay.value=projectTrack(tools.track,camera,width,height)}
})
onClickOutside(menu,()=>tools.layers=false)
let scene
function dimension(flat){
  tools.flat=flat
  if(view.inside)changeView(false)
  else scene?.refresh()
}
function follow(){
  if(view.inside)changeView(false)
  tools.follow=!tools.follow
  if(tools.follow)tools.robot=true
  scene.refresh()
}
function syncView(){
  view.min=Math.floor(scene.bounds.min.z*10)/10
  view.max=Math.ceil(scene.bounds.max.z*10)/10
  view.cut=scene.cutZ
  view.roof=scene.autoCut!==null
  view.inside=scene.interior
}
function cut(z){
  scene.cut(typeof z==='number'&&z>=view.max?null:z)
  syncView()
}
function changeView(inside){
  if(!scene)return
  tools.follow=false
  view.blocked=false
  if(inside)view.blocked=props.frame.mapFrame&&!props.robotView||!scene.inside(props.robotView)
  else scene.reset()
  syncView()
}
function reset(){
  changeView(view.inside&&props.frame.mapFrame)
}
watch([()=>props.robotView,()=>props.paused],([robot,paused])=>{
  if(!robot||paused)return
  view.blocked=false
  if(view.inside)scene.followRobot(robot)
})
watch([host,()=>props.capture],([element,capture],_,cleanup)=>{
  if(!element)return
  scene=lidar(element,{cumulative:true,project,capture:capture?tools:null})
  const detach=props.decoration&&scene.attach(props.decoration)
  if(!tools.enhanced)scene.enhance(false)
  const stop=watch([()=>props.frame,()=>props.track,()=>props.paused],([frame,track,paused],previous)=>{
    if(!frame||paused)return
    if(!capture&&track!==previous?.[1])scene.track(track)
    tools.track=capture?displayTrack(frame.track??track,frame):[]
    if(!tools.track.length)tools.follow=false
    if(!previous?.[2]&&previous?.[0]===frame)scene.refresh()
    else scene.paint(frame)
    syncView()
  },{immediate:true})
  cleanup(()=>{
    stop();detach?.();scene.dispose();scene=null;projection.value=null
    tools.track=[];tools.follow=false;view.blocked=false;view.inside=false
  })
},{flush:'post'})
defineExpose({projection,zoom:factor=>scene?.zoom(factor),reset,get inside(){return view.inside},refresh:()=>scene?.refresh()})
</script>

<template>
<div v-if="frame" class="taskCloud" ref="host"></div>
<slot v-if="frame&&projection" name="overlay" v-bind="projection"/>
<svg v-if="capture&&frame&&tools.track.length" class="cloudTrace" role="img" aria-label="FAST-LIO 机器人位置与轨迹">
  <g v-if="tools.trail" fill="none" stroke-linecap="round" stroke-linejoin="round">
    <path :d="overlay.path" stroke="#0a253f" stroke-width="5"/>
    <path :d="overlay.path" stroke="#64efff" stroke-width="2.5"/>
  </g>
  <g v-if="tools.robot&&overlay.last" class="cloudRobot" :transform="'translate('+overlay.last+')'">
    <circle r="17" fill="#145acc" stroke="white" stroke-width="2"/>
    <path :d="paths.dog" transform="translate(-12,-12)" fill="none" stroke="white" stroke-width="2" stroke-linejoin="round"/>
  </g>
</svg>
<Teleport defer :to="toolbar||'body'" :disabled="!toolbar">
<div class="cloudBar" :class="{captureBar:capture,embedded:toolbar}">
  <div v-if="capture&&!toolbar" class="viewCaption" :title="status">{{ tools.flat?'二维点云':'三维点云' }}</div>
  <div v-if="capture" class="cloudTools viewTools" role="group" aria-label="点云视图" :title="status">
    <Button variant="ghost" size="sm" :aria-pressed="tools.flat" title="二维俯视" @click="dimension(true)">2D</Button>
    <Button variant="ghost" size="sm" :aria-pressed="!tools.flat" title="三维点云" @click="dimension(false)">3D</Button>
    <Button variant="ghost" size="sm" aria-label="跟随机器人" :aria-pressed="tools.follow" :disabled="!tools.track.length" @click="follow"
      :title="tools.track.length?'跟随机器人位置，平移取消跟随':'等待与点云同步的 FAST-LIO 位置'">
      <SvgIcon name="scan"/>
    </Button>
    <div ref="menu" class="cloudOptions" @keydown.esc.stop="tools.layers=false">
      <Button variant="ghost" size="sm" title="图层" aria-label="图层" :aria-expanded="tools.layers" @click="tools.layers=!tools.layers"><SvgIcon name="layers"/></Button>
      <div v-if="tools.layers" class="cloudMenu ws-menu">
        <label><Switch v-model="tools.cloud" @update:model-value="scene?.refresh()"/>点云</label>
        <label><Switch v-model="tools.grid" @update:model-value="scene?.refresh()"/>参考网格</label>
        <label><Switch v-model="tools.trail" :disabled="!tools.track.length"/>轨迹</label>
        <label><Switch v-model="tools.robot" :disabled="!tools.track.length"/>机器人位置</label>
        <span>{{tools.track.length?'FAST-LIO 里程计':'尚未收到同步位置'}}</span>
      </div>
    </div>
  </div>
  <slot/>
  <div v-if="frame" class="cloudViews" :class="{viewTools:capture}">
    <Button variant="ghost" size="sm" :aria-pressed="tools.enhanced" title="点云表面混合与 EDL 深度增强" @click="tools.enhanced=!tools.enhanced;scene.enhance(tools.enhanced)">增强</Button>
    <Button variant="ghost" size="sm" v-if="!tools.flat&&(frame.mapFrame||frame.cameraInit||frame.levelled||frame.step)" :title="view.inside?'返回地图全景':frame.mapFrame?'跟随机器狗，拖动环视，滚轮缩放':'从空旷处观察，拖动环视，滚轮缩放'" @click="changeView(!view.inside)">{{ view.inside?'外部视角':'内部视角' }}</Button>
    <Button variant="ghost" size="sm" v-if="!externalReset" :title="view.inside&&frame.mapFrame?'恢复机器狗正前方视角':'恢复默认取景和自动去顶'" @click="reset" aria-label="重置视角"><SvgIcon v-if="capture" name="reset"/><template v-else>重置视角</template></Button>
  </div>
  <span v-if="frame?.mapFrame&&!robotView&&(view.inside||view.blocked)" class="cloudNotice" role="status">{{view.inside?'定位中断，视角停留在上次位置':'等待机器狗定位和雷达位置'}}</span>
  <span v-else-if="view.blocked" class="cloudNotice" role="status">暂未找到足够的内部空间，已保留当前视角</span>
</div>
</Teleport>
<div v-if="frame&&view.max-view.min>.2" class="cloudCut">
  <Button variant="ghost" size="sm" v-if="view.roof" :title="view.cut===null?'根据地图高度隐藏顶层':'取消剖切，显示包括顶层在内的全部点云'" @click="cut(view.cut===null?'auto':null)">{{ view.cut===null?'自动去顶':'显示全部' }}</Button>
  <span v-else>高度剖切</span>
  <input type="range" aria-label="高度剖切" title="相对建图原点的剖切高度" :min="view.min" :max="view.max" step="0.1" :value="view.cut??view.max" @input="cut($event.target.valueAsNumber)">
  <output>{{ view.cut===null?'全部':view.cut.toFixed(1)+' m' }}</output>
</div>
</template>

<style scoped>
.cloudTrace{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
.captureBar{left:14px;gap:6px;align-items:flex-start;z-index:2}
.captureBar .viewCaption{margin-right:auto;color:#f0f5fc;pointer-events:auto}
.captureBar .cloudTools button{padding:0 6px;margin:0}
.captureBar .cloudViews{gap:6px;margin-left:0}
.cloudOptions{position:relative}
.cloudMenu{display:flex;position:absolute;z-index:2;top:calc(100% + 10px);right:0;flex-direction:column;min-width:160px}
.cloudOptions .cloudMenu{max-height:calc(100cqh - 80px)}
.cloudMenu label{display:flex;align-items:center;gap:12px;padding:6px 8px;white-space:nowrap}
.cloudMenu label :deep([data-slot=switch]){margin:0;padding:0;min-width:32px;height:18px;border-radius:12px;background:var(--edge);border:1px solid transparent}
.cloudMenu label :deep([data-slot=switch][data-state=checked]){background:#2563da}
.cloudMenu label:has(:disabled){opacity:.55;cursor:default}
.cloudMenu span{font-size:12px;line-height:1.5;color:var(--muted);padding:6px 8px 3px;border-top:1px solid var(--edge)}
.cloudBar{flex-wrap:wrap;color:white}
.cloudBar.embedded{display:contents}
.cloudViews{display:flex;margin-left:auto;gap:8px}
.cloudNotice{width:100%;text-align:right}
.cloudCut{position:absolute;bottom:14px;right:16px;display:flex;align-items:center;gap:10px;color:white;
  padding:6px 12px;background:#0c111ad9;border-radius:7px;font-size:12px;font-variant-numeric:tabular-nums}
.cloudCut button{height:auto;background:transparent;border:0;color:#8de3ff;padding:2px 0;font-size:inherit}
.cloudCut button:hover{text-decoration:underline}
.cloudCut input{width:clamp(85px,10vw,185px);accent-color:#53cdef;cursor:pointer}
.cloudCut output{min-width:4.2em;text-align:right}
#mapCloud .cloudCut{right:auto;left:18px;bottom:18px}
</style>
