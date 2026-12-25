<script setup>
import Button from '../../shared/ui/Button.vue'
import Input from '../../shared/ui/Input.vue'
import {Map as MapIcon,X,Check,RotateCcw} from '@lucide/vue'
import LoadingHint from '../../shared/components/LoadingHint.vue'
import {computed,ref,watch} from 'vue'
import {SvgIcon} from '../../app/workspace.js'
import MapAlignment from '../../mapping/workspace/MapAlignment.vue'
import ResourcePreview from '../../data/library/ResourcePreview.vue'

const props=defineProps({maps:Array,pending:Boolean,selected:String,onboard:String,locked:Boolean,busy:Boolean})
const emit=defineEmits(['select','saved','close'])
const candidate=ref(props.selected)
const aligning=ref(null),query=ref('')
const shown=computed(()=>{
  const term=query.value.trim().toLowerCase()
  return term?props.maps.filter(m=>[m.name,m.id,m.created?.slice(0,10)].some(v=>v?.toLowerCase().includes(term))):props.maps
})
const picked=computed(()=>shown.value.find(m=>m.id===candidate.value))
const preview=ref(null),dimension=ref(2),previewError=ref('')
watch(picked,()=>{dimension.value=2;previewError.value=''})
function setDimension(value){
  if(value===dimension.value)return
  previewError.value=''
  dimension.value=value
}
const switching=computed(()=>picked.value&&picked.value.id!==props.selected)
const showLocked=ref(false)
watch([picked,()=>props.locked],()=>{showLocked.value=false;if(props.locked)aligning.value=null})
function switchMap(){
  if(props.locked)showLocked.value=true
  else if(switching.value&&!props.busy)emit('select',picked.value.id)
}
const resolutions=ref({})
function metadata(map){
  const date=map.created?.slice(0,10)
  const resolution=map.resolution??resolutions.value[map.id]
  const scale=resolution&&Number((resolution*100).toFixed(2))+' cm/格'
  return [date,scale].filter(Boolean).join(' · ')
}
function canAlign(m){
  return m.mode!=='survey'&&m.hasGrid!==false&&/^[a-f0-9]{32}$/.test(m.id)
}
</script>

<template>
  <div class="picker browsing">
    <div class="heading">
      <h2>选择地图</h2>
      <span v-if="!pending" class="count">{{shown.length}}</span>
      <label v-if="pending||maps.length" class="search">
        <SvgIcon name="find"/>
        <Input type="search" aria-label="搜索地图" placeholder="搜索地图名称或日期" v-model="query" @keydown.esc="query=''"/>
      </label>
      <slot name="actions"/>
      <Button size="icon-sm" variant="ghost" aria-label="关闭地图选择" @click="$emit('close')"><X/></Button>
    </div>
    <div class="collection">
    <div class="detail" role="region" aria-label="地图预览">
      <template v-if="picked">
        <div class="map-stage">
          <ResourcePreview ref="preview" :key="picked.id" class="thumb large" base="/sensors/"
            :dimension="dimension" thumbnail interactive :item="{...picked,type:'map'}" @error="previewError=$event"/>
          <div class="preview-tools">
          <Button size="icon-sm" variant="ghost" v-if="!locked&&!busy&&canAlign(picked)" type="button" class="align" title="地图转正"
                  aria-label="地图转正" @click="aligning=picked">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M4 10a8 8 0 0 1 15-3l1 2m0-5v5h-5M3 21h18"/>
              <rect x="7" y="10" width="10" height="7" rx="1" transform="rotate(-14 12 13.5)"/>
            </svg>
          </Button>
            <Button variant="ghost" size="icon-sm" aria-label="重置地图视角" title="重置视角" @click="preview.reset()"><RotateCcw/></Button>
            <div v-if="picked.hasCloud" role="group" aria-label="地图维度">
              <Button v-for="d in [2,3]" :key="d" variant="ghost" size="sm" :aria-pressed="dimension===d"
                :title="d===2?'栅格地图':'点云地图'" @click="setDimension(d)">{{d}}D</Button>
            </div>
          </div>
          <div v-if="previewError" class="preview-error" role="alert">{{previewError}}
            <Button variant="outline" size="sm" @click="preview.retry()">重试</Button>
          </div>
        </div>
        <div class="caption">
          <div class="summary">
            <h3 :title="picked.name||picked.id">{{picked.name||picked.id}}</h3>
            <span v-if="showLocked" role="status" class="notice">请先停止任务，再切换地图</span>
            <span v-else>{{metadata(picked)}}</span>
          </div>
        </div>
      </template>
      <span v-else class="prompt">选择地图查看预览</span>
    </div>
    <div class="catalog">
      <LoadingHint v-if="pending"><p role="status">正在读取地图…</p></LoadingHint>
      <p v-else-if="!maps.length" class="empty"><MapIcon :size="36" :stroke-width="1.4"/>暂无导航地图</p>
      <p v-else-if="!shown.length" role="status">未找到地图 <Button size="sm" variant="outline" @click="query=''">清除搜索</Button></p>
      <div class="cards">
        <div v-for="m in shown" :key="m.id" :data-map-id="m.id" class="card" :class="{picked:picked===m}">
          <button type="button" class="openMap" :title="m.name||m.id" :aria-pressed="picked===m" @click="candidate=m.id">
            <ResourcePreview aria-hidden="true" class="thumb" base="/sensors/" :dimension="2" thumbnail
              :item="{...m,type:'map'}" @grid="resolutions[m.id]=$event.resolution"/>
            <span v-if="m.id===onboard" class="map-tag" role="img" aria-label="机器人正在使用此地图" title="机器人正在使用此地图"></span>
            <span v-if="picked===m" class="tick"><Check :size="16"/></span>
            <span class="name">{{m.name||m.id}}</span>
          </button>
        </div>
      </div>
    </div>
    <Button v-if="switching" class="switch-map" :disabled="busy" title="切换本地预览" @click="switchMap">{{selected?'切换地图':'使用地图'}}</Button>
    </div>
    <MapAlignment v-if="aligning" :id="aligning.id" :copy-name="aligning.name||aligning.id" @close="aligning=null" @saved="aligning=null;query='';candidate=$event.id;$emit('saved',$event)"/>
  </div>
</template>

<style scoped>
.picker{display:flex;flex-direction:column;min-width:0;min-height:0;container-type:inline-size;background:var(--surface);color:var(--ink);--inset:clamp(16px,2vw,32px)}
.heading{display:flex;align-items:center;flex-wrap:wrap;gap:10px;flex:none;padding:var(--inset) var(--inset) 0}
h2{font-size:20px;line-height:1.5;font-weight:650;margin:0}
.count{color:var(--muted);font-size:13px;background:var(--field);padding:2px 8px;border-radius:7px}
.empty{flex-direction:column;min-height:220px;border:1px dashed var(--edge);background:var(--panel);margin:0;border-radius:12px}
.search{display:flex;align-items:center;margin-left:auto;color:var(--muted);padding:0 10px;gap:7px;height:36px;border:1px solid var(--edge);width:clamp(150px,24cqw,280px);background:var(--field);border-radius:8px}
.search:focus-within{outline:2px solid var(--accent)}
.search input[type=search]{min-width:0;flex:1;border:0;box-shadow:none;background:transparent;font:inherit;font-size:13px;padding:0;outline:none;color:var(--ink)}
.catalog{flex:1;min-height:0;overflow:auto;overscroll-behavior:contain;scrollbar-width:thin;padding:var(--inset)}
p{display:flex;justify-content:center;align-items:center;gap:12px;margin:15vh 0;color:var(--muted)}
.cards{display:grid;gap:clamp(12px,1.5cqw,22px);grid-template-columns:repeat(auto-fill,minmax(min(100%,300px),1fr))}
.card{position:relative;min-width:0;border-radius:13px;background:var(--panel);border:1px solid var(--edge);overflow:hidden}
.card:has(.openMap:is(:hover,:focus-visible)){border-color:var(--accent);box-shadow:0 3px 14px #16438712}
.card button{border:0;margin:0;background:none;box-shadow:none;cursor:pointer;color:inherit;padding:0}
.card .openMap{display:flex;align-items:stretch;flex-direction:column;gap:0;width:100%;height:100%;text-align:left;white-space:normal;outline-offset:-3px}
.thumb{height:clamp(168px,24vh,216px);display:grid;place-items:center;min-height:0;grid-template:minmax(0,1fr)/minmax(0,1fr);overflow:hidden;pointer-events:none;
  background-color:color-mix(in srgb,var(--surface) 76%,#90b4dc 24%);background-image:linear-gradient(#668bb213 1px,transparent 1px),linear-gradient(90deg,#668bb213 1px,transparent 1px);background-size:20px 20px;background-position:center}
.thumb :deep(canvas){display:block;width:100%;height:100%}
.thumb :deep(canvas[hidden]){display:none}
.name{margin:13px 14px 5px;font:600 14px/1.45 var(--ui-font);overflow-wrap:anywhere}
.align svg{width:17px;height:17px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
.collection{display:contents}
.browsing{height:min(46rem,88dvh);--inset:24px;background:var(--panel);font-size:14px}
.browsing .heading{padding-top:20px;gap:12px}
.browsing .search{width:min(40%,320px);height:38px;background:var(--surface)}
.browsing .search input[type=search]{font-size:15px}
.browsing .collection{display:grid;flex:1;min-height:0;grid-template-columns:minmax(0,1.32fr) minmax(0,1fr);grid-template-rows:minmax(0,1fr) auto;gap:14px 24px;padding:22px var(--inset)}
.detail{min-height:0;display:grid;grid-row:1/3;grid-template-rows:subgrid}
.switch-map{grid-area:2/2;place-self:center end;min-width:108px}
.browsing .thumb,.prompt{height:100%;border-radius:10px;background:var(--surface)}
.browsing .thumb :deep(> canvas){filter:grayscale(1)}
.map-stage{position:relative;min-height:0;overflow:hidden;border-radius:10px;background:var(--surface)}
.detail .large{position:absolute;inset:0;pointer-events:auto;overscroll-behavior:contain}
.large :deep(> canvas){cursor:grab;touch-action:none}
.large :deep(> canvas:active){cursor:grabbing}
.large :deep(.cloudCut),.large :deep(.cloudBar),.large :deep(> output){display:none}
.large :deep(.previewPending){position:absolute;inset:50% auto auto 50%;transform:translate(-50%,-50%)}
.preview-tools,.preview-tools [role=group]{display:flex;gap:6px;align-items:center}
.preview-tools{position:absolute;top:12px;right:12px}
.preview-tools [role=group],.preview-tools>button{background:var(--panel);border:1px solid var(--edge);border-radius:9px;padding:3px;height:36px;gap:2px}
.preview-tools>button{width:36px}
.preview-tools button{color:var(--muted)}
.preview-tools [role=group] button{height:28px;padding:0 12px;font-size:14px}
.preview-tools button:hover{background:var(--field);color:var(--ink)}
.preview-tools button[aria-pressed=true]{background:var(--tint);color:var(--accent)}
.preview-error{position:absolute;inset:auto 12px 12px;display:flex;align-items:center;justify-content:center;gap:12px;background:var(--panel);padding:8px;border-radius:8px}

.prompt{display:grid;place-items:center;color:var(--muted)}
.caption{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.summary{min-width:0;flex:1}
.caption .notice{color:var(--warning)}
.caption h3{margin:0;font-size:18px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.summary span{color:var(--muted);font-size:14px;font-variant-numeric:tabular-nums}
.browsing .catalog{grid-area:1/2;padding:0 4px 0 0;scrollbar-gutter:stable}
.browsing .cards{grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.browsing .card{border:none;background:none;box-shadow:none;border-radius:0}
.browsing .openMap{border-radius:10px}
.browsing .openMap .thumb{height:auto;aspect-ratio:1;padding:12%;box-shadow:inset 0 0 0 1px var(--edge);transition:box-shadow .18s}
.browsing .openMap:hover .thumb{box-shadow:inset 0 0 0 1px var(--muted)}
.browsing .picked .openMap .thumb{box-shadow:inset 0 0 0 2px var(--accent)}
.browsing .openMap:focus-visible{outline:2px solid var(--accent)}
.browsing .name{margin:8px 2px 2px;font-size:14px;line-height:20px;font-weight:500;overflow-wrap:anywhere;text-wrap:balance}
.map-tag,.tick{position:absolute;display:flex;align-items:center;top:10px}
.map-tag{left:8px;width:22px;height:22px;justify-content:center;cursor:help}
.map-tag::before{content:'';width:9px;height:9px;border-radius:50%;background:var(--positive);box-shadow:0 0 0 3px var(--surface)}
.tick{right:10px;justify-content:center;width:21px;height:21px;border-radius:50%;background:var(--accent);color:var(--surface)}
@container (min-width:1080px){
  .browsing .collection{grid-template-columns:1fr 1fr}
  .browsing .cards{grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}
}
@container (max-width:760px){
  .browsing .collection{grid-template-columns:minmax(0,1fr) 32%;gap:14px}
  .browsing .cards{grid-template-columns:1fr}
}
@container (max-width:470px){
  .search{order:3;width:100%}
}
</style>
