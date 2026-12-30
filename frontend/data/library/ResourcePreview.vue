<script setup>
import Button from '../../shared/ui/Button.vue'
import LoadingHint from '../../shared/components/LoadingHint.vue'
import {ref,shallowRef,watch,onBeforeUnmount} from 'vue'
import {useElementVisibility} from '@vueuse/core'
import {SvgIcon} from '../../app/workspace.js'
import {mapCloud,positions} from '../../perception/cloud/pcd.js'
import {darkView} from '../../shared/renderers/viewTheme.js'
import CumulativeCloud from '../../perception/cloud/CumulativeCloud.vue'
import {offlinePlan} from '../../mapping/viewer/offlinePlan.js'
import {surface,gridTrack} from '../../mapping/viewer/surface.js'
import {glyph} from './library.js'
import {channel,readTrace} from './archive.js'
import RunChart from '../replay/RunChart.vue'

const props=defineProps({item:Object,interactive:Boolean,original:Boolean,overlay:Object,floorOnly:Boolean,dimension:Number,thumbnail:Boolean,track:Boolean,measure:Boolean,base:String})
const emit=defineEmits(['grid','error','plan'])
const host=ref(),canvas=ref(),label=ref(''),failed=ref(false)
const visible=useElementVisibility(host)
const spatial=shallowRef(null),viewer=ref(),levelled=shallowRef()
const row=props.item
const planar=row.type==='sim'&&row.mode==='grid'
const run=shallowRef()
const id=encodeURIComponent(row.id)
const light=ref(false)
const attempts=ref(0),loading=ref(false)
let view,grid,cloudReady=false
async function read(url,signal,decode=res=>res.json()){
  const res=await fetch(props.base?new URL(url,new URL(props.base,location.href)):url,{signal})
  if(!res.ok||res.status===204)throw Error('预览不可用')
  return decode(res)
}
watch([visible,()=>props.dimension,attempts],async([active,dimension],_,cleanup)=>{
  if(!active)return
  const controller=new AbortController()
  const signal=controller.signal
  cleanup(()=>controller.abort())
  light.value=planar||row.type==='map'&&(row.hasGrid!==false||grid?.offline)&&dimension!==3
  failed.value=false
  loading.value=true
  try{
    if(planar){
      if(run.value)return
      const data=await readTrace(row.id,signal)
      if(!data.samples.some(s=>s.pose))throw Error('无轨迹数据')
      if(!signal.aborted)run.value=data
      return
    }
    view??=surface(host.value,canvas.value,label,props.interactive,props.thumbnail,darkView.value)
    // A switch to 3D can cancel the first 2D fetch before the grid (and
    // the measured track) arrives. The cloud remains usable without a grid.
    if(!grid&&row.type==='map'&&row.hasGrid!==false){
      try{
        const next=await read((row.mode==='slam'?'./scene-maps?id=':'./maps/grid?id=')+id,signal)
        if(signal.aborted)return
        grid=next
        view.grid(grid)
        view.track(props.track||!dimension)
        emit('grid',grid)
      }catch(e){
        if(signal.aborted||light.value)throw e
        emit('error','未能加载地图轨迹：'+e.message)
      }
    }
    if(light.value){
      view.dimension(2)
    }else if(cloudReady){
      view.dimension(3)
    }else{
      let points
      if(row.type==='sim'){
        const data=await read('./simulation/read?id='+id+'&at=0',signal)
        const scan=data.frames[0]?.scan
        if(!scan?.length)throw Error('无激光数据')
        points=scan.flatMap((v,i)=>[v*Math.cos(i*2*Math.PI/scan.length),v*Math.sin(i*2*Math.PI/scan.length),0])
      }else if(row.mode==='slam')points=await read('./scene-maps?cloud=1&id='+id,signal,positions)
      else if(row.type==='map')points=await mapCloud(row.id,row.staticPoints,signal,props.base?props.base+'maps/':undefined)
      else points=await read('./library/preview?dataset='+id,signal,positions)
      if(!signal.aborted){
        if(props.dimension&&row.type==='map'&&row.mode!=='slam'){
          spatial.value={xyz:points,cameraInit:!row.staticPoints&&row.mode==='pcd'&&/^pcd-[0-9a-f]{64}$/.test(row.id)}
          if(spatial.value.cameraInit&&row.hasGrid===false){
            const plan=offlinePlan(points)
            if(plan){
              levelled.value={xyz:plan.xyz,cameraInit:false,levelled:true}
              grid=plan.grid
              view.grid(grid)
              emit('plan',{tilt:plan.tilt,yaw:plan.yaw})
              emit('grid',grid)
            }else emit('error','地面支撑不足，已保留原始视角')
          }
        }else view.cloud(points)
        cloudReady=true
      }
    }
  }catch(e){
    if(!signal.aborted){failed.value=true;emit('error',e.message)}
  }finally{
    if(!signal.aborted)loading.value=false
  }
})
watch([()=>props.floorOnly,()=>props.overlay],([on,overlay])=>{
  const g=overlay||grid
  if(g?.offline)view.grid({...g,pixels:on?g.ground:g.pixels})
})
watch(darkView,dark=>view?.theme(dark))
watch(()=>props.track,on=>view?.track(on))
watch(()=>props.measure,on=>view?.measure(on))
onBeforeUnmount(()=>view?.dispose())
function retry(){
  emit('error','')
  attempts.value++
}
defineExpose({reset:()=>viewer.value?viewer.value.reset():view?.reset(),retry})
</script>

<template>
<div ref="host" :class="{light}">
  <canvas v-if="!planar" ref="canvas" :hidden="failed||!!spatial&&dimension===3"></canvas>
  <CumulativeCloud v-if="spatial&&dimension===3" ref="viewer" :key="original" :frame="levelled&&!original?levelled:spatial"
    :track="track?gridTrack(grid,3):undefined" external-reset/>
  <RunChart v-if="run" :channels="[channel(run,'pose','#2260ce')]" :ms="run.duration" :duration="run.duration"/>
  <output v-if="interactive&&!failed&&!loading">{{ label }}</output>
  <Button variant="outline" size="sm" v-if="failed&&interactive&&!dimension" class="retryPreview" @click="retry">重新预览</Button>
  <SvgIcon v-else-if="failed" :name="glyph[item.type]" :size="44"/>
  <LoadingHint v-else-if="loading&&interactive"><span class="previewPending" role="status">正在加载…</span></LoadingHint>
</div>
</template>
