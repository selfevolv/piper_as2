<script setup>
import {computed,ref,shallowRef,watch} from 'vue'
import {useElementVisibility} from '@vueuse/core'
import {sensorRequest,SvgIcon} from '../../app/workspace.js'
import {loadResult} from '../../navigation/patrol/patrolStore.js'
import {glyph,kind} from './library.js'
import PatrolTrack from '../replay/PatrolTrack.vue'
import ResourcePreview from './ResourcePreview.vue'

const {item,items,interactive}=defineProps({item:Object,items:Array,interactive:Boolean})
const host=ref(),visible=useElementVisibility(host)
const result=shallowRef(),grid=shallowRef()
const map=computed(()=>items.find(m=>m.type==='map'&&!m.deleted&&m.hasGrid&&item.related?.includes(m.id)&&
  m.version===item.version&&m.frame==='map'&&item.frame==='map'))
watch(()=>interactive&&map.value?.id,async (key,_,cleanup)=>{
  let stale=false
  cleanup(()=>{stale=true})
  grid.value=null
  if(!key)return
  const url=map.value.mode==='slam'?'./scene-maps':'./maps/grid'
  try{
    const g=await sensorRequest(url+'?id='+encodeURIComponent(key))
    if(!stale&&g.version===item.version&&!g.yaw)grid.value=g
  }catch{ /* Keep the measured positions when the map is offline. */ }
},{immediate:true})
const track=computed(()=>{
  if(item.type==='point')return [[item.x,item.y]]
  if(item.type==='route')return item.stops.map(s=>s.temporary??items.find(p=>p.id===s.pointId)).filter(Boolean).map(p=>[p.x,p.y])
  return result.value?.track||item.track||[]
})
watch(visible,async on=>{
  if(on&&item.type==='result'&&!result.value){
    try{result.value=await loadResult(item.id)}catch{result.value={}}
  }
})
</script>

<template>
  <ResourcePreview v-if="['bag','sim','map'].includes(item.type)" :item="item" :interactive="interactive"/>
  <div v-else class="summaryPreview" ref="host">
    <PatrolTrack compact v-if="track.length" :grid="grid" :points="track" :plan="result?.plan" :trace="item.type==='result'||item.type==='activity'"/>
    <template v-else><SvgIcon :name="glyph[item.type]" :size="30"/><b>{{ kind(item) }}</b></template>
  </div>
</template>
