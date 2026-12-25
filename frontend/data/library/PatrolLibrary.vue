<script setup>
import Button from '../../shared/ui/Button.vue'
import NearbyStops from '../../navigation/patrol/NearbyStops.vue'
import NavigationDiagnostics from '../../simulation/evaluation/NavigationDiagnostics.vue'
import {computed,inject,ref,shallowRef,watch} from 'vue'
import {sensorRequest,SvgIcon} from '../../app/workspace.js'
import {loadResult,patrolLink,sameBinding} from '../../navigation/patrol/patrolStore.js'
import {actions} from '../../navigation/patrol/patrol.js'
import {glyph,kind,stamp} from './library.js'
import PatrolTrack from '../replay/PatrolTrack.vue'

const {item,items}=defineProps({item:Object,items:Array})
const emit=defineEmits(['select','action','notify'])
const bench=inject('bench')
const states={arrived:'已到达',completed:'已完成',blocked:'受阻',failed:'未完成',paused:'已暂停',cancelled:'已取消',interrupted:'已中断'}
const stationActions={...actions,dwell:'Nav2 停留'}
const trace=computed(()=>item.type==='result')
const scene=computed(()=>item.binding.kind==='scene')
const link=computed(()=>patrolLink(item,bench))
const byId=computed(()=>new Map(items.filter(r=>!r.deleted).map(r=>[r.id,r])))
const related=computed(()=>(item.related||[]).map(id=>byId.value.get(id)).filter(Boolean))
const map=computed(()=>related.value.find(r=>r.type==='map'&&r.version===item.binding.version&&r.frame===item.binding.frame&&
  (scene.value?r.mode==='slam'&&r.sceneId===item.binding.id:r.id===item.binding.id)))
const others=computed(()=>related.value.filter(row=>row.type!=='point'))
const used=computed(()=>item.type==='point'&&related.value.some(r=>r.type==='route'))
const stations=computed(()=>{
  if(item.type==='point')return [item]
  return (item.stops||[]).map(s=>{
    if(s.temporary)return {...s.temporary,name:'临时站点',action:s.action}
    const p=byId.value.get(s.pointId)
    return p?.type==='point'&&sameBinding(item.binding,p.binding)?{...p,action:s.action}:null
  })
})
const arrivalOnly=computed(()=>stations.value.length>0&&stations.value.every(s=>s?.action==='arrive'))
const invalid=computed(()=>stations.value.some(p=>!p))
const grid=shallowRef(null),result=shallowRef(null),failure=ref(''),mapFailed=ref(false)
const points=computed(()=>trace.value?result.value?.track||[]:invalid.value?[]:stations.value.map(p=>[p.x,p.y]))
const metric=(n,u,d=2)=>Number.isFinite(n)?n.toFixed(d)+' '+u:'不可用'
const xy=p=>p.x.toFixed(2)+' / '+p.y.toFixed(2)+' m'
const mode=computed(()=>scene.value?'仿真 · Nav2':item.environment==='sim'?'栅格预演':'历史记录 · 离线路径预览')

watch(()=>item.id,async(_,__,onCleanup)=>{
  result.value=null
  failure.value=''
  if(!trace.value)return
  let current=true
  onCleanup(()=>{current=false})
  try{
    const data=await loadResult(item.id)
    if(!current)return
    if(!sameBinding(data.binding,item.binding))throw Error('任务地图已变化，请刷新重试')
    result.value=data
  }catch(e){if(current)failure.value=e.message}
},{immediate:true})

// A scene ID alone cannot establish that today's map matches a historical route.
watch([()=>item.id,()=>map.value?.id],async ([,id],_,onCleanup)=>{
  grid.value=null
  mapFailed.value=false
  if(!id)return
  let current=true
  onCleanup(()=>{current=false})
  try{
    const url=scene.value?'./scene-maps':'./maps/grid'
    const data=await sensorRequest(url+'?id='+encodeURIComponent(id))
    if(!current)return
    if(!sameBinding({...item.binding,version:data.version,frame:data.mapFrame??data.frame??'map'},item.binding)||
        data.yaw||!data.origin||!data.resolution||data.width*data.height!==data.pixels?.length)
      throw Error()
    grid.value=data
  }catch{if(current)mapFailed.value=true}
},{immediate:true})
</script>

<template>
  <div id="patrolDesk">
    <div v-if="failure||invalid||trace&&!result" class="waiting" role="status">
      {{failure||(invalid?'巡检点缺失或地图版本不一致，无法绘制路线。':'正在读取轨迹…')}}
    </div>
    <PatrolTrack v-else :key="item.id" :points="points" :stations="stations" :grid="grid" :trace="trace" :scene="scene"
                 :plan="result?.plan" :telemetry="result?.telemetry" @select="emit('select',$event)"/>
    <aside>
      <div class="ws-heading">
        <h2>{{ kind(item) }}</h2>
        <Button variant="ghost" size="icon-sm" class="ws-tool" aria-label="重命名" @click="emit('action','rename',[item])"><SvgIcon name="edit"/></Button>
        <Button variant="ghost" size="icon-sm" class="ws-tool warn" aria-label="移入回收站" :disabled="used" :title="used?'请先从路线移除此点':'移入回收站'"
                @click="emit('action','trash',[item])"><SvgIcon name="trash"/></Button>
      </div>
      <template v-if="trace">
        <div class="outcome">
          <strong>{{states[item.status]}}</strong>
          <span>已完成 {{item.completed}} / {{item.total}} 站</span>
        </div>
        <NearbyStops :stops="item.nearby"/>
        <dl>
          <dt>执行环境</dt><dd>{{mode}}</dd>
          <dt>用时</dt><dd>{{metric(item.duration,'s',1)}}</dd>
          <dt>行程</dt><dd>{{metric(item.travel,'m')}}</dd>
          <dt>{{ scene?'峰值速度':'预演峰值速度' }}</dt><dd>{{metric(item.speedMax,'m/s')}}</dd>
          <template v-if="item.uncertaintyMax!=null">
            <dt title="平面位置两个方向上较大的标准差">最大定位 σ</dt><dd>{{metric(item.uncertaintyMax,'m',3)}}</dd>
          </template>
          <dt title="本次任务中出现碰撞接触的仿真步数">碰撞接触步数</dt><dd>{{item.contacts??'不可用'}}</dd>
          <dt>初始计划</dt><dd>{{item.planned?item.planned+' 点':'不可用'}}</dd>
          <dt>轨迹采样</dt><dd>{{item.samples}} 点</dd>
        </dl>
        <NavigationDiagnostics v-if="result?.evaluation||result?.commands?.length" :key="item.id" :frame="result" archive/>
        <p v-if="item.message">{{item.message}}</p>
        <p v-if="item.source&&!byId.has(item.source)">关联录制不可用。</p>
      </template>
      <dl v-else-if="item.type==='point'">
        <dt>X / Y</dt><dd>{{xy(item)}}</dd>
        <dt>朝向</dt><dd>{{item.yaw==null?'自动':item.yaw+'°'}}</dd>
      </dl>
      <dl v-else>
        <dt>巡检安排</dt><dd>{{item.stops.length}} 站 · {{item.loops}} 圈</dd>
      </dl>
      <dl>
        <dt>{{scene?'仿真场景':'导航地图'}}</dt><dd>{{item.binding.name}}</dd>
        <dt>地图版本</dt><dd :title="item.binding.version">{{item.binding.version.slice(0,16)}}</dd>
        <dt>坐标系</dt><dd>{{item.binding.frame}}</dd>
        <dt>{{trace?'记录时间':'修改时间'}}</dt><dd>{{stamp((!trace&&item.updated)||item.created)}}</dd>
      </dl>
      <p v-if="mapFailed||!map" role="status">缺少可用的同版本栅格，仅显示地图坐标。</p>
      <a v-if="link&&!invalid" :href="link" class="dcPrimary" id="openPatrol" title="核对地图版本后加载，需手动启动任务" @click="scene&&Object.assign(bench,{requestedScene:item.binding.id,requestedMapId:item.binding.version})">在{{scene?'仿真导航':'机载巡检'}}中打开</a>
      <template v-if="item.type==='route'&&!invalid">
        <h3>巡检顺序<small v-if="arrivalOnly">全部仅到达</small></h3>
        <component v-for="(stop,i) in stations" :key="i" :is="stop.id?'button':'div'" class="reference" @click="stop.id&&emit('select',stop.id)">
          <span :title="stop.id?stop.name:xy(stop)">{{i+1}}　{{stop.name}}</span><small v-if="!arrivalOnly">{{stationActions[stop.action]}}</small><SvgIcon v-if="stop.id" name="next" :size="13"/>
        </component>
      </template>
      <template v-if="others.length">
        <h3>关联资源</h3>
        <button v-for="row in others" :key="row.id" class="reference" :data-id="row.id" @click="emit('select',row.id)">
          <SvgIcon :name="glyph[row.type]"/><span :title="row.name">{{row.name}}</span><small>{{kind(row)}}</small>
          <SvgIcon name="next" :size="13"/>
        </button>
        <p v-if="used">移除此点时需要一并选择所有引用路线。</p>
      </template>
    </aside>
  </div>
</template>

<style scoped>
#patrolDesk{min-height:400px}
.waiting{display:grid;place-items:center;background:#12253b;color:#bdcde2}
.ws-heading{gap:6px}
h2{flex:1;font-size:16px}
h3{margin:18px 0 6px;font-size:14px;display:flex;justify-content:space-between;align-items:center}
h3 small{font-weight:400}
p,small{color:var(--muted);font-size:12px}
p{margin:10px 0;overflow-wrap:anywhere}
.outcome strong{font-size:22px}
.outcome{display:flex;align-items:center;justify-content:space-between;margin-top:12px;font-size:13px}
#openPatrol{display:block;padding:7px;text-align:center;margin-top:16px;font-size:13px}
.reference{display:flex;align-items:center;gap:8px;padding:9px 4px;background:transparent;border:0;border-radius:0;border-bottom:1px solid var(--edge);color:var(--ink);width:100%}
button.reference:hover{background:var(--surface)}
.reference span{flex:1;text-align:left;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
</style>
