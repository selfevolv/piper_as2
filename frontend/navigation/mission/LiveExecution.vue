<script setup>
import {computed,ref,watch} from 'vue'
import {Check,Navigation,Repeat2,House} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
import {routeProgress} from '../patrol/patrol.js'

import {matchesExecution} from './executionSnapshot.js'

const props=defineProps({state:Object,snapshot:Object})
const progress=computed(()=>routeProgress(props.state))
const list=ref(null),expanded=ref(-1)
watch([()=>props.state.id,()=>props.state.mapId,()=>progress.value.active],()=>{expanded.value=-1})
const taskId=ref(null)
watch(()=>props.snapshot,()=>{taskId.value=null})
const verified=computed(()=>matchesExecution(props.snapshot,props.state))
watch([verified,()=>props.state.id],([matches,id])=>{
 if(matches&&id&&!taskId.value)taskId.value=id
},{immediate:true})
const snapshot=computed(()=>verified.value&&(!taskId.value||taskId.value===props.state.id)?props.snapshot:null)
const stations=computed(()=>{
 const {kind,returnHome}=props.state
 const waypoints=props.state.waypoints??[]
 return waypoints.map(([x,y,yaw],i)=>{
   const home=kind==='return'||(returnHome&&i===waypoints.length-1)
   const point=snapshot.value?.stations[i]
   return {home,name:home?'返回起点':point?.name||'站点 '+(i+1),
     position:x.toFixed(2)+', '+y.toFixed(2),
     heading:yaw==null||props.state.auto_yaw?.[i]?'自由朝向':(yaw*180/Math.PI).toFixed(1)+'°'}
 })
})
const title=computed(()=>{
 const stops=stations.value.filter(s=>!s.home)
 if(!stops.length)return props.state.kind==='return'?'返航':'导航任务'
 if(snapshot.value?.route)return snapshot.value.route.name
 return stops.length===1?'单点导航':'多点巡检'
})
watch([list,()=>progress.value.active,expanded],([el,active])=>{
 const i=expanded.value>=0?expanded.value:active
 const row=el?.children[i]
 if(!row)return
 const top=row.offsetTop,bottom=top+row.offsetHeight
 if(top<el.scrollTop)el.scrollTop=top
 else if(bottom>el.scrollTop+el.clientHeight)el.scrollTop=bottom-el.clientHeight
},{flush:'post'})
</script>

<template>
 <section class="routeExecution live-route" aria-label="执行端巡检路线">
  <div class="route-name">
   <b :title="state.mapId?'地图 '+state.mapId:undefined">{{title}}</b>
   <span v-if="progress.loops>1"><Repeat2 :size="16"/>{{progress.loop}} / {{progress.loops}} 圈</span>
  </div>
  <div v-if="progress.total" class="progress-caption">
   <progress :value="progress.completed" :max="progress.total" aria-label="任务进度"/>
   <span role="status" id="patrolProgress" :data-completed="progress.completed"
     :aria-label="'已完成 '+progress.completed+' / '+progress.total+' 站'">{{progress.completed}} / {{progress.total}}</span>
  </div>
  <ol ref="list">
   <li v-for="(station,i) in stations" :key="i" :aria-current="i===progress.active?'step':undefined" :class="{done:i<progress.visited}">
    <Button variant="ghost" class="station" :aria-expanded="expanded===i"
      :aria-label="station.name+(i===progress.active?'，当前站':i<progress.visited?'，已完成':'')+'，查看坐标和朝向'"
      @click="expanded=expanded===i?-1:i">
     <div class="marker">
      <Check v-if="i<progress.visited" :size="16"/>
      <House v-else-if="station.home" :size="15"/>
      <template v-else>{{i+1}}</template>
     </div>
     <div class="station-name">
      <b>{{station.name}}</b>
      <small v-if="expanded===i">{{station.position}} m · {{station.heading}}</small>
     </div>
     <Navigation v-if="i===progress.active" class="current" :size="17"/>
    </Button>
   </li>
  </ol>
 </section>
</template>

<style scoped>
.live-route{font-variant-numeric:tabular-nums;min-width:0}
.route-name,.progress-caption,.route-name span{display:flex;align-items:center;gap:8px}
.route-name,.progress-caption{justify-content:space-between}
.route-name b{font-size:17px}
.route-name span,.progress-caption span{font-size:14px;color:var(--muted);flex:none}
.progress-caption{margin:10px 0 16px;gap:14px}
.live-route progress{min-width:0;flex:1;accent-color:var(--brand)}
.live-route progress::-webkit-progress-value{background:var(--brand)}
.live-route ol{position:relative;max-height:clamp(148px,calc(100dvh - 410px),470px);scrollbar-width:thin;overscroll-behavior:contain}
.live-route li{margin:3px 0}
.live-route .station{justify-content:flex-start;gap:12px;padding:10px 12px;border-radius:10px;min-height:46px;height:auto;width:100%;text-align:left;color:var(--ink)}
.live-route li[aria-current] .station{background:var(--tint)}
.marker{display:grid;place-items:center;flex:none;width:26px;height:26px;border-radius:50%;background:var(--field);font-size:14px;font-weight:550;color:var(--muted)}
.done .marker{background:color-mix(in srgb,var(--positive) 12%,transparent);color:var(--positive)}
.done b{color:var(--muted)}
li[aria-current] .marker{background:var(--brand);color:white}
.station-name{min-width:0;display:grid;gap:3px}
.station-name b{font-size:15px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-weight:500}
.station-name small{font-size:14px;font-weight:400;white-space:normal}
.current{margin-left:auto;color:var(--accent)}
</style>
