<script setup>
import {PopoverRoot,PopoverTrigger,PopoverContent} from 'reka-ui'
import {Layers,Check,ChevronUp} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
import {computed,reactive,shallowRef,watch,onBeforeUnmount,ref} from 'vue'

const props=defineProps(['state','planner','structured','objects','ortho'])
const showOrtho=defineModel('showOrtho')
const emit=defineEmits(['update'])
const layers=[
 ['plan','全局路径','#70a6ff'],['prediction','局部轨迹','#43ec9d'],
 ['hits','局部障碍','#ff4755'],['inflation','地形与膨胀区','#ffab43'],['unknown','未知','#a7a2cd']
]
const areas=layers.filter(([key])=>['hits','inflation','unknown'].includes(key))
const open=ref(false)
const show=reactive({structure:true,objects:true,...Object.fromEntries(layers.map(([key])=>[key,true]))})
const raster=shallowRef(null),elapsed=ref(0)
let received=performance.now()
const clock=setInterval(()=>{elapsed.value=(performance.now()-received)/1000},200)
onBeforeUnmount(()=>clearInterval(clock))
watch(()=>props.state,()=>{received=performance.now();elapsed.value=0})
const view=computed(()=>props.state?.connected&&props.state?.pose?props.state.localView:null)
const age=item=>(item?.ageAtRead??(item?.age+props.state?.age))+elapsed.value
const fresh=item=>item&&age(item)>=0&&age(item)<2
const grid=computed(()=>fresh(view.value?.grid)?view.value.grid:null)
const cloud=computed(()=>fresh(view.value?.cloud)?view.value.cloud:null)
const occupied=computed(()=>fresh(view.value?.occupied)?view.value.occupied.data:null)
const cylinders=computed(()=>fresh(view.value?.cylinders)?view.value.cylinders:null)
const inflated=computed(()=>fresh(view.value?.inflated)?view.value.inflated.data:null)
const attempts=computed(previous=>{
 const list=view.value?.attempts
 if(!Array.isArray(list)||!['running','returning'].includes(props.state?.phase))return null
 const valid=list.filter(fresh)
 return previous?.length===valid.length&&valid.every((item,i)=>item===previous[i])?previous:valid
})
const fan=computed(()=>['running','returning'].includes(props.state?.phase)&&fresh(view.value?.fan)?view.value.fan.data:null)
const prediction=computed(()=>{
 const t=view.value?.trajectory
 return ['running','returning'].includes(props.state?.phase)&&fresh(t)&&Array.isArray(t.points)&&
   t.points.every(p=>Array.isArray(p)&&p.length===2&&p.every(Number.isFinite))?t.points:null
})
watch(grid,async (g,_,cleanup)=>{
 let cancelled=false
 cleanup(()=>{cancelled=true})
 if(!g){raster.value=null;return}
 const {mapId,epoch}=props.state
 const sampled=received-1000*(g.age+props.state.age)
 try{
  const {w,h,origin,yaw,res,cells}=g
  if(![w,h].every(n=>Number.isInteger(n)&&n>0&&n<=512)||!(res>0)||
    origin.length!==2||![...origin,res,yaw].every(Number.isFinite)||typeof cells!=='string')throw Error()
  const packed=Uint8Array.from(atob(cells),c=>c.charCodeAt(0))
  const reader=new Blob([packed]).stream().pipeThrough(new DecompressionStream('deflate')).getReader()
  const data=new Uint8Array(w*h)
  let offset=0
  for(;;){
   const {value,done}=await reader.read()
   if(done)break
   if(cancelled||offset+value.length>data.length){await reader.cancel();throw Error()}
   data.set(value,offset);offset+=value.length
  }
  if(offset!==data.length||data.some(v=>v>4))throw Error()
  if(!cancelled)raster.value={g,data,mapId,epoch,sampled,
   unknown:Math.round(100*data.reduce((n,v)=>n+(v===4),0)/data.length),
   obstacles:data.reduce((n,v)=>n+(v===3),0)}
 }catch{if(!cancelled)raster.value=null}
},{immediate:true})
// Keep the last complete frame during decode, with its own expiry and map binding.
const displayed=computed(()=>{
 const r=raster.value
 if(!grid.value||!r||r.mapId!==props.state.mapId||r.epoch!==props.state.epoch)return null
 return received+1000*elapsed.value-r.sampled<2000?r:null
})
const tile=computed(()=>{
 if(!displayed.value)return null
 const {g,data}=displayed.value
 const canvas=document.createElement('canvas')
 canvas.width=g.w;canvas.height=g.h
 const ctx=canvas.getContext('2d'),image=ctx.createImageData(g.w,g.h)
 const colors=[null,show.inflation&&[255,171,67,70],show.inflation&&[255,144,38,132],
  show.hits&&[255,71,85,255],show.unknown&&[167,162,205,55]]
 // ROS row zero is at the lower edge of the map.
 for(let y=0;y<g.h;y++)for(let x=0;x<g.w;x++){
  const color=colors[data[y*g.w+x]]
  if(color)image.data.set(color,4*((g.h-1-y)*g.w+x))
 }
 ctx.putImageData(image,0,0)
 return {...g,tile:canvas,hits:show.hits?data:null}
})
watch(()=>[show.structure,show.objects,show.plan,show.prediction,prediction.value,tile.value,cloud.value,fan.value,occupied.value,inflated.value,attempts.value,cylinders.value],()=>{
 emit('update',{structure:show.structure,objects:show.objects,plan:show.plan,trajectory:show.prediction?prediction.value:null,grid:tile.value,cloud:cloud.value,
  heights:prediction.value?view.value.trajectory.heights:null,
  cylinders:cylinders.value,
  occupied:occupied.value,inflated:inflated.value,attempts:attempts.value,fan:show.prediction?fan.value:null})
},{immediate:true})
const gridStats=computed(()=>{
 if(!displayed.value)return ''
 const {obstacles,unknown}=displayed.value
 return '障碍 '+obstacles+' 格 · 未知 '+unknown+'%'
})
const status=computed(()=>{
 if(!props.state?.connected)return '未连接'
 if(!props.state?.pose)return '等待定位'
 if(!view.value)return '暂无局部数据'
 if(!grid.value)return view.value.grid?'局部图已过期':'等待局部图'
 if(!tile.value)return '读取局部图中'
 return '局部图 '+((received-displayed.value.sampled)/1000+elapsed.value).toFixed(1)+' 秒前'
})
const gridExpired=computed(()=>props.state?.connected&&props.state.pose&&view.value?.grid&&!grid.value)
</script>

<template>
 <div class="layers" role="group" aria-label="导航图层" @keydown.esc.stop="open=false">
  <PopoverRoot v-model:open="open">
   <PopoverTrigger as-child>
    <Button variant="ghost" size="sm" class="legend-toggle" type="button" aria-label="图层">
     <Layers/>图层
     <ChevronUp class="chevron"/>
    </Button>
   </PopoverTrigger>
   <PopoverContent side="top" align="start" :side-offset="7" :collision-padding="10"
     aria-label="图层显示设置">
    <div class="legend-items">
    <Button v-if="ortho" variant="ghost" size="sm" type="button" :aria-pressed="showOrtho" @click="showOrtho=!showOrtho">
     <span class="sample"><i style="background:#b8bfca"/></span>正射影像<Check v-if="showOrtho"/>
    </Button>
    <Button v-if="structured" variant="ghost" size="sm" type="button" :aria-pressed="show.structure" @click="show.structure=!show.structure">
     <span class="sample"><i style="background:#c1d2df"/></span>空间结构<Check v-if="show.structure"/>
    </Button>
    <Button v-if="objects&&show.structure" variant="ghost" size="sm" type="button" :aria-pressed="show.objects" @click="show.objects=!show.objects">
     <span class="sample"><i style="background:#90c8ce"/></span>物体轮廓<Check v-if="show.objects"/>
    </Button>
    <Button variant="ghost" size="sm" v-for="[key,label,color] in layers" :key="key" type="button"
      :title="key==='plan'&&!state?.available?'机载导航就绪后显示规划路径':key==='plan'&&!state?.pathPreview?'机载服务暂不支持路径预览':undefined"
      :aria-pressed="show[key]" @click="show[key]=!show[key]">
     <span class="sample"><i :style="{background:color}"/></span>
     {{key==='prediction'&&planner?planner+' 轨迹':label}}
     <Check v-if="show[key]"/>
    </Button>
    <div class="detail">{{gridStats||status}}</div>
    </div>
   </PopoverContent>
  </PopoverRoot>
  <div class="areas" role="group" aria-label="地图区域">
   <Button v-for="[key,label,color] in areas" :key="key" variant="ghost" size="xs"
     type="button" :title="label" :aria-pressed="show[key]" @click="show[key]=!show[key]">
    <i :style="{'--swatch':color}"/>{{key==='hits'?'障碍':label}}
   </Button>
  </div>
  <small v-if="gridExpired&&!open">{{status}}</small>
 </div>
</template>

<style scoped>
.layers,.legend-items,small{background:var(--view-tool);color:var(--view-ink);box-shadow:0 3px 12px #0003;backdrop-filter:blur(12px)}
.layers{position:absolute;bottom:42px;left:12px;display:flex;align-items:center;border-radius:11px;padding:4px;gap:5px}
.areas{display:flex;align-items:center}
.areas button{font:500 13px system-ui;color:inherit;gap:6px;padding:0 9px;height:32px}
.areas button[aria-pressed=false]{color:var(--view-muted)}
.areas button[aria-pressed=true] i{background:var(--swatch)}
.areas button[aria-pressed=false] i{box-shadow:inset 0 0 0 1.5px var(--swatch)}
@container (max-width:460px){.areas{display:none}}
.layers .legend-toggle,.legend-items button{display:flex;align-items:center;gap:8px;font:500 13px system-ui;color:inherit;padding:0 10px;height:32px;border-radius:7px;background:transparent}
.layers .legend-toggle,.layers button:enabled:hover{background:var(--view-hover)}
.legend-toggle .chevron{width:14px;color:var(--view-muted)}
.legend-toggle[data-state=open] .chevron{transform:rotate(180deg)}
.legend-items{width:196px;padding:5px;border-radius:11px;max-height:var(--reka-popover-content-available-height);overflow:auto}
.legend-items button{width:100%;justify-content:flex-start;height:34px}
.legend-items button[aria-pressed=false]{color:var(--view-muted)}
.legend-items button[aria-pressed=false] .sample{opacity:.4}
.legend-items button svg{margin-left:auto;color:var(--view-ink);width:15px}
.sample{width:18px;display:grid;place-items:center}
i{width:9px;height:9px;border-radius:50%}
small,.detail{font-size:12px;color:var(--view-muted);font-variant-numeric:tabular-nums}
small{position:absolute;bottom:calc(100% + 6px);left:0;white-space:nowrap;padding:5px 10px;border-radius:7px}
.detail{margin:4px 5px 0;padding:5px}
</style>
