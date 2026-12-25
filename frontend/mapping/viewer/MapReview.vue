<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed,ref,shallowRef,watch} from 'vue'
import {SvgIcon} from '../../app/workspace.js'
import {fields} from '../../data/library/library.js'
import {sourceLabel} from '../../data/library/archive.js'
import ResourcePreview from '../../data/library/ResourcePreview.vue'
import MapLink from '../workspace/MapLink.vue'
import {gridTrack} from './surface.js'
import ResourceFacts from '../../data/library/ResourceFacts.vue'

const {item,items}=defineProps({item:Object,items:Array})
defineEmits(['show'])
const view=ref(),grid=shallowRef(),dimension=ref(item.hasGrid===false?3:2)
const track=ref(true),measure=ref(false),error=ref('')
watch(dimension,()=>{measure.value=false;error.value=''})
const details=computed(()=>{
  const g=grid.value,f=fields(item)
  return {场景:f.场景,来源:sourceLabel(item),格式:item.format,建图方式:f.建图方式,文件大小:f.文件大小,创建时间:f.创建时间,...(g&&{
    分辨率:+(g.resolution*100).toFixed(3)+' cm',地图尺寸:f.地图尺寸,
    偏航角:+((g.yaw||0)*180/Math.PI).toFixed(3)+'°',原点:g.origin.map(n=>+n.toFixed(4)).join(', ')+' m'
  })}
})
</script>

<template>
<div class="reviewTools">
  <div class="ws-switch" role="group" aria-label="地图视图">
    <Button variant="ghost" size="sm" :disabled="item.hasGrid===false" :aria-pressed="dimension===2" @click="dimension=2">二维栅格</Button>
    <Button variant="ghost" size="sm" :disabled="!item.hasCloud" :aria-pressed="dimension===3" @click="dimension=3">三维点云</Button>
  </div>
  <div class="mapReviewActions" role="group" aria-label="地图工具">
    <Button as="a" variant="outline" size="sm" v-if="item.mode!=='slam'" :href="'#map/'+item.id"><SvgIcon name="map"/>地图详情</Button>
    <Button variant="ghost" size="sm" v-if="gridTrack(grid,dimension).length" :aria-pressed="track" @click="track=!track"><SvgIcon name="trail"/>轨迹</Button>
    <Button variant="ghost" size="sm" v-if="dimension===2" :disabled="!grid" :aria-pressed="measure" @click="measure=!measure"><SvgIcon name="ruler"/>测距</Button>
    <Button variant="outline" size="sm" title="重置视角" :disabled="dimension===2&&!grid" @click="view.reset()"><SvgIcon name="reset"/>复位</Button>
    <Button as="a" variant="outline" size="sm" v-if="item.mode==='pcd'" :href="'./maps/export?id='+encodeURIComponent(item.id)" download>下载 PCD</Button>
  </div>
</div>
<ResourcePreview ref="view" class="mapReview" :item="item" interactive :track="track" :measure="measure"
  :dimension="dimension" @grid="grid=$event" @error="error=$event"/>
<aside><h2>{{ item.hasGrid===false?'点云信息':'地图信息' }}</h2><p v-if="error" role="alert">{{ error }} <Button variant="outline" size="sm" @click="view.retry()">重试</Button></p>
  <MapLink :item="item"/>
  <dl><template v-for="(v,k) in details" :key="k"><dt>{{ k }}</dt><dd :title="k==='来源'?item.originNote:undefined">{{ v??'—' }}</dd></template></dl>
  <ResourceFacts :item="item" :items="items" links-only @select="$emit('show','#view/'+$event)"/>
</aside>
</template>

<style scoped>
.reviewTools{justify-content:space-between;gap:10px;flex-wrap:wrap;padding-block:9px}
.reviewTools .mapReviewActions{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.reviewTools .mapReviewActions [aria-pressed=true]{background:var(--tint);color:var(--accent)}
</style>
