<script setup>
import Button from '../../shared/ui/Button.vue'
import {layoutPins} from './pinLayout.js'
import {patrolPins,pinHeight} from './patrolPins.js'
import {computed,onBeforeUnmount,ref,watch} from 'vue'
import {Plane,Raycaster,Vector3} from 'three'
import CumulativeCloud from '../../perception/cloud/CumulativeCloud.vue'
import {projectTrack} from '../../perception/cloud/cloudTrack.js'

const props=defineProps(['previewing','previewPaths','id','frame','error','visible','stops','progress','selected','localization','pose','path','locked','adding'])
const emit=defineEmits(['select','pick','retry'])
const cloud=ref(null),pins=patrolPins()
const robotView=computed(()=>{
 const loc=props.localization
 const position=loc?.sensorXYZ,heading=props.pose?.[2]
 if(!loc?.localized||loc.mapId!==props.id||!Array.isArray(position)||position.length!==3||
    !position.every(Number.isFinite)||!Number.isFinite(heading))return null
 return {position,heading}
})
const inside=computed(()=>cloud.value?.inside)
const selectable=computed(()=>!props.locked&&!inside.value)
const editing=computed(()=>props.adding&&selectable.value)
const stations=computed(()=>props.stops.map((point,i)=>{
 if(!point)return null
 const chosen=props.locked&&!props.previewing?props.progress.active===i:props.selected===i
 const color=props.locked&&!props.previewing?i<props.progress.visited?'#54edc4':chosen?'#ffbe54':'#ffdf9e':chosen?'#2267f2':'#4588ed'
 return {point,color,chosen}
}))
watch(stations,items=>{
 pins.update(items)
 cloud.value?.refresh()
},{immediate:true})
onBeforeUnmount(pins.dispose)
// Nav2 goals and paths are planar. Project the same map XY plane both ways,
// including when the camera is tilted. A wall return is never a goal height.
const plane=new Plane(new Vector3(0,0,1),0)
function ground(event){
 const {camera,width,height}=cloud.value.projection
 const {left,top}=event.currentTarget.getBoundingClientRect()
 const ray=new Raycaster()
 ray.setFromCamera({x:2*(event.clientX-left)/width-1,y:1-2*(event.clientY-top)/height},camera)
 return ray.ray.intersectPlane(plane,new Vector3())
}
let start
watch([editing,()=>props.visible],()=>{start=null})
function begin(e){
 if(!editing.value||!cloud.value?.projection||e.button!==0||e.shiftKey||!e.target.closest('.taskCloud'))return
 const point=ground(e)
 if(!point)return
 e.stopPropagation()
 e.currentTarget.setPointerCapture(e.pointerId)
 start={point,id:e.pointerId,x:e.clientX,y:e.clientY}
}
function finish(e){
 if(!start||start.id!==e.pointerId)return
 const {point,x,y}=start
 start=null
 const end=ground(e)
 const yaw=end&&Math.hypot(e.clientX-x,e.clientY-y)>7?Math.atan2(end.y-point.y,end.x-point.x):null
 emit('pick',[point.x,point.y,yaw])
}
function marker([x,y,yaw],camera,width,height,z=0){
 const p=new Vector3(x,y,z).project(camera)
 if(!(p.z>=-1&&p.z<=1))return []
 let angle=null
 if(!z&&Number.isFinite(yaw)){
  const q=new Vector3(x+Math.cos(yaw)*.01,y+Math.sin(yaw)*.01,0).project(camera)
  angle=Math.atan2((p.y-q.y)*height,(q.x-p.x)*width)*180/Math.PI
 }
 return [{x:(1+p.x)*width/2,y:(1-p.y)*height/2,angle}]
}
function cloudLabels(camera,width,height){
 const points=stations.value.map((stop,i)=>{
  if(!stop)return null
  const [m]=marker(stop.point,camera,width,height,pinHeight)
  return m?{x:m.x,y:m.y,i,...stop}:null
 })
 return layoutPins(points,width,height,{radius:15,lift:21,bottom:64}).filter(Boolean).sort((a,b)=>Number(a.chosen)-Number(b.chosen))
}
</script>

<template>
 <div class="globalCloud" :class="{adding:editing}" @pointerdown.capture="begin" @pointerup="finish" @pointercancel="start=null" @lostpointercapture="start=null">
  <div v-if="!frame" class="empty" role="status">
   {{error||'正在读取三维地图…'}} <Button variant="outline" size="sm" v-if="error" @click="emit('retry')">重试</Button>
  </div>
  <CumulativeCloud v-else ref="cloud" toolbar="#patrolCloudTools" :frame="frame" :robot-view="robotView" :paused="!visible" :decoration="pins.group">
   <template #overlay="{camera,width,height}">
    <svg v-if="camera" class="projection" aria-label="全局路径、巡检点与机载定位">
     <path v-for="(segment,i) in previewPaths" :key="i"
       :d="projectTrack(segment.map(([x,y])=>[x,y,0]),camera,width,height).path"
       stroke="#70a6ff" stroke-width="4" fill="none"/>
     <path v-if="path.length" :d="projectTrack(path.map(([x,y])=>[x,y,0]),camera,width,height).path"
       stroke="#70a6ff" stroke-width="4" fill="none"/>
     <template v-for="labels in [cloudLabels(camera,width,height)]">
      <template v-for="m in labels" :key="'line'+m.i">
       <g v-if="m.anchor" :stroke="m.chosen?'white':'#cbe3ff'" :stroke-width="m.chosen?2.5:1.5">
        <line :x1="m.x" :y1="m.y" :x2="m.anchor.x" :y2="m.anchor.y"/>
        <circle :cx="m.anchor.x" :cy="m.anchor.y" r="3" :fill="m.color"/>
       </g>
      </template>
      <g v-for="m in labels" :key="m.i" :transform="'translate('+[m.x,m.y]+')'"
         :class="{editable:selectable}" @click.stop="selectable&&emit('select',m.i)">
       <title>巡检点 {{m.i+1}}</title>
       <circle v-if="m.chosen" r="19" :fill="m.color" fill-opacity=".35"/>
       <g stroke-linejoin="round" stroke-width="2"
         :fill="m.chosen||locked&&!previewing?m.color:'#f4f8ff'" :stroke="m.chosen||locked&&!previewing?'white':m.color">
        <circle v-if="m.anchor" r="14"/>
        <path v-else d="M-6 12a14 14 0 1 1 12 0L0 21Z"/>
       </g>
       <text text-anchor="middle" y="4" :fill="locked&&!previewing?'#14293e':m.chosen?'white':'#144aa2'" font-weight="600" font-size="12">{{m.i+1}}</text>
      </g>
     </template>
     <g v-for="m in !inside&&pose?marker(pose,camera,width,height):[]" key="pose" :transform="'translate('+[m.x,m.y]+')'">
      <title>AS2 机载定位</title>
      <circle r="10" fill="#166aff" stroke="white" stroke-width="2"/>
      <path v-if="m.angle!==null" :transform="'rotate('+m.angle+')'" d="M18 0L-5 -6L-2 0L-5 6Z" fill="white" stroke="#166aff"/>
     </g>
    </svg>
   </template>
  </CumulativeCloud>
 </div>
</template>

<style scoped>
.globalCloud,.projection{position:absolute;inset:0;width:100%;height:100%}
.projection{pointer-events:none;filter:drop-shadow(0 1px 2px #00162b88)}
.adding :deep(.taskCloud){cursor:crosshair;touch-action:none}
.editable{pointer-events:auto;cursor:pointer}
</style>
