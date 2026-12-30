<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed,ref,shallowRef,watch,onBeforeUnmount} from 'vue'
import {SvgIcon} from '../../app/workspace.js'
import {fields} from '../../data/library/library.js'
import {sourceLabel} from '../../data/library/archive.js'
import ResourcePreview from '../../data/library/ResourcePreview.vue'
import {offlinePlan,alignFloor,overlayFloor} from './offlinePlan.js'
import {mapCloud} from '../../perception/cloud/pcd.js'
import MapLink from '../workspace/MapLink.vue'
import {gridTrack,mapTile} from './surface.js'
import ResourceFacts from '../../data/library/ResourceFacts.vue'

const {item,items}=defineProps({item:Object,items:Array})
defineEmits(['show'])
const view=ref(),grid=shallowRef(),dimension=ref(item.hasGrid===false?3:2)
const plan=ref(),original=ref(false),floorOnly=ref(false)
const peers=computed(()=>(items||[]).filter(o=>o.id!==item.id&&o.mode==='pcd'&&!o.staticPoints&&/^pcd-[0-9a-f]{64}$/.test(o.id)))
const layers=shallowRef({}),pending=ref(''),warning=ref('')
const overlay=computed(()=>Object.keys(layers.value).length?overlayFloor(grid.value,Object.values(layers.value)):null)
const controller=new AbortController()
onBeforeUnmount(()=>controller.abort())
async function compare(id){
  warning.value=''
  if(layers.value[id]){
    const rest={...layers.value}
    delete rest[id]
    layers.value=rest
    return
  }
  pending.value=id
  try{
    const points=await mapCloud(id,false,controller.signal)
    const other=offlinePlan(points)
    if(!other)throw Error('未找到稳定地面')
    layers.value={...layers.value,[id]:alignFloor(grid.value,other.grid)}
  }catch(e){warning.value=e.message}
  finally{pending.value=''}
}
function download(){
  const g=overlay.value||grid.value
  const canvas=document.createElement('canvas')
  const scale=Math.max(1,Math.min(5,Math.floor(4096/Math.max(g.width,g.height))))
  canvas.width=Math.max(420,g.width*scale)
  canvas.height=g.height*scale+64
  const ctx=canvas.getContext('2d')
  ctx.imageSmoothingEnabled=false
  ctx.fillStyle='#17293e'
  ctx.fillRect(0,0,canvas.width,canvas.height)
  ctx.drawImage(mapTile({...g,pixels:floorOnly.value?g.ground:g.pixels},false),(canvas.width-g.width*scale)/2,0,g.width*scale,g.height*scale)
  ctx.fillStyle='#ffffff'
  ctx.font='14px Microsoft YaHei, sans-serif'
  ctx.fillText(item.id.slice(4,12)+'   /   10 cm 每格   ·   离线复核，非导航地图',12,canvas.height-40)
  ctx.fillRect(12,canvas.height-20,scale*10,3)
  ctx.fillText('1 m',18+scale*10,canvas.height-14)
  ctx.font='12px Microsoft YaHei, sans-serif'
  ctx.fillText((floorOnly.value?'白 地面':'深蓝 高处结构   蓝灰 物体   白 地面')+'   灰 未知'+(overlay.value?'   青 补充'+(floorOnly.value?'   橙 共同缺口':''):''),102,canvas.height-14)
  const a=document.createElement('a')
  a.href=canvas.toDataURL()
  a.download=item.id.slice(0,12)+(floorOnly.value?'-ground':'-plan')+(overlay.value?'-overlay':'')+'-10cm-preview.png'
  a.click()
}
const track=ref(true),measure=ref(false),error=ref('')
watch(dimension,()=>{measure.value=false;error.value=''})
const details=computed(()=>{
  const g=grid.value,f=fields(item)
  return {场景:f.场景,来源:sourceLabel(item),格式:item.format,建图方式:f.建图方式,文件大小:f.文件大小,创建时间:f.创建时间,...(g&&{
    分辨率:+(g.resolution*100).toFixed(3)+' cm',地图尺寸:g.offline?(g.width*.1).toFixed(1)+' × '+(g.height*.1).toFixed(1)+' m':f.地图尺寸,
    ...(!g.offline&&{偏航角:+((g.yaw||0)*180/Math.PI).toFixed(3)+'°'}),原点:g.origin.map(n=>+n.toFixed(4)).join(', ')+' m'
  })}
})
</script>

<template>
<div class="reviewTools">
  <div class="ws-switch" role="group" aria-label="地图视图">
    <Button v-if="plan" variant="ghost" size="sm" :aria-pressed="dimension===2" @click="dimension=2">离线平面图</Button>
    <Button v-else variant="ghost" size="sm" :disabled="item.hasGrid===false" :aria-pressed="dimension===2" @click="dimension=2">二维栅格</Button>
    <Button variant="ghost" size="sm" :disabled="!item.hasCloud" :aria-pressed="dimension===3" @click="dimension=3">三维点云</Button>
  </div>
  <div class="mapReviewActions" role="group" aria-label="地图工具">
    <Button v-if="plan&&dimension===3" variant="outline" size="sm" @click="original=!original">{{ original?'自动找平':'查看原始倾角' }}</Button>
    <Button v-if="plan&&dimension===2" variant="outline" size="sm" :aria-pressed="floorOnly" @click="floorOnly=!floorOnly">{{floorOnly?'显示结构':'仅看地面'}}</Button>
    <Button v-if="plan&&dimension===2" variant="outline" size="sm" @click="download">保存平面图</Button>
    <Button as="a" variant="outline" size="sm" v-if="item.mode!=='slam'&&!plan" :href="'#map/'+item.id"><SvgIcon name="map"/>地图详情</Button>
    <Button variant="ghost" size="sm" v-if="gridTrack(grid,dimension).length" :aria-pressed="track" @click="track=!track"><SvgIcon name="trail"/>轨迹</Button>
    <Button variant="ghost" size="sm" v-if="dimension===2" :disabled="!grid" :aria-pressed="measure" @click="measure=!measure"><SvgIcon name="ruler"/>测距</Button>
    <Button variant="outline" size="sm" title="重置视角" :disabled="dimension===2&&!grid" @click="view.reset()"><SvgIcon name="reset"/>复位</Button>
    <Button as="a" variant="outline" size="sm" v-if="item.mode==='pcd'" :href="'./maps/export?id='+encodeURIComponent(item.id)" download>下载 PCD</Button>
  </div>
</div>
<ResourcePreview ref="view" class="mapReview" :item="item" interactive :track="track" :measure="measure"
  :dimension="dimension" :original="original" :floor-only="floorOnly" :overlay="overlay" @plan="plan=$event" @grid="grid=$event" @error="error=$event"/>
<aside><h2>{{ item.hasGrid===false?'点云信息':'地图信息' }}</h2><p v-if="error" role="alert">{{ error }} <Button variant="outline" size="sm" @click="view.retry()">重试</Button></p>
  <section v-if="plan" class="planInfo">
    <strong>{{ dimension===2?'离线建图 · 10 cm / 格':original?'原始坐标':'地面已找平' }}</strong>
    <p>拟合倾角 {{ plan.tilt.toFixed(1) }}° · 水平旋转 {{ plan.yaw.toFixed(1) }}°</p>
    <template v-if="dimension===2">
      <div v-if="!floorOnly">深蓝 · 高处结构　蓝灰 · 物体</div>
      <div>白色 · 实测地面　灰色 · 未知</div>
      <p>仅供测量与复核，不能用于导航。</p>
      <strong v-if="peers.length">叠加同场地点云</strong>
      <button v-for="o in peers" :key="o.id" type="button" :disabled="!!pending" :aria-pressed="!!layers[o.id]" @click="compare(o.id)">
        {{ o.name }} {{ pending===o.id?'配准中':layers[o.id]?'✓ '+layers[o.id].matches+' 格重合':'＋' }}
      </button>
      <p v-if="warning" role="alert">{{ warning }}</p>
      <p v-if="overlay&&floorOnly">橙色 · 所选各图都有上方回波、均无地面回波，共 {{ overlay.common }} 格。请从侧面复核。</p>
      <p v-if="overlay">青色 · 其他采集补充 {{ overlay.added }} 格，配准可能有误差。再次点击可取消。</p>
    </template>
    <p v-else>切换到离线平面图，查看地面覆盖并测距。原始 PCD 保持不变。</p>
  </section>
  <MapLink v-else :item="item"/>
  <dl><template v-for="(v,k) in details" :key="k"><dt>{{ k }}</dt><dd :title="k==='来源'?item.originNote:undefined">{{ v??'—' }}</dd></template></dl>
  <ResourceFacts :item="item" :items="items" links-only @select="$emit('show','#view/'+$event)"/>
</aside>
</template>

<style scoped>
.planInfo{padding:12px;border:1px solid var(--accent);border-radius:10px;line-height:1.7;font-size:13px}
.planInfo button{display:block;width:100%;text-align:left;background:var(--tint);border-radius:6px;padding:6px;margin-top:5px;cursor:pointer}
.planInfo button[aria-pressed=true]{color:var(--accent);outline:1px solid currentColor}
.planInfo strong{font-size:15px}
.planInfo p{margin:6px 0}
.reviewTools{justify-content:space-between;gap:10px;flex-wrap:wrap;padding-block:9px}
.reviewTools .mapReviewActions{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.reviewTools .mapReviewActions [aria-pressed=true]{background:var(--tint);color:var(--accent)}
</style>
