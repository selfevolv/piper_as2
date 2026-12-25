<script setup>
import Button from '../../shared/ui/Button.vue'
import {ref,shallowRef,computed,onMounted,onBeforeUnmount,watch} from 'vue'
import {SvgIcon} from '../../app/workspace.js'
import {fmt,num} from '../../app/format.js'
import {sourceLabel} from '../library/archive.js'
import TraceReview from './TraceReview.vue'
import Cloud from '../../perception/cloud/Cloud.vue'
import TopicDiagnostics from '../../perception/diagnostics/TopicDiagnostics.vue'
import Timeline from './Timeline.vue'

const {item,bags,positions}=defineProps({item:Object,bags:Array,positions:Map})
defineEmits(['show'])
const canvas=ref(),point=shallowRef(),player=ref(),side=ref()
const record=shallowRef(),snapshot=shallowRef({rows:[]})
const note=ref(''),retryAt=ref(0),tab=ref(0),wide=ref(false),more=ref(false)
const position=ref(positions.get(item.id)??0),scan=shallowRef(),frame=ref(0)
const query='?dataset='+encodeURIComponent(item.id)
const controller=new AbortController()
const duration=computed(()=>record.value?.duration||0)
const quality=computed(()=>record.value?.quality)
const pc=computed(()=>snapshot.value.rows.find(r=>r.type.endsWith('/PointCloud2')))
const imu=computed(()=>snapshot.value.rows.find(r=>r.type.endsWith('/Imu')))
const frames=computed(()=>pc.value?.events||imu.value?.events||[])

const options=computed(()=>quality.value?issues(quality.value,pc.value,imu.value):[])
const tracks=computed(()=>[['点云',pc.value?.events.map(x=>x[0])||[],'#2358cb'],
  ['IMU',imu.value?.events.map(x=>x[0])||[],'#0b9281'],['异常',options.value.map(x=>x.at),'#d35521']])
const range=computed(()=>record.value?.partial?'当前片段 '+fmt(record.value.begin/1000,1)+' – '+fmt(record.value.end/1000,1)+' s':'全段')
const runtime=computed(()=>record.value?.partial?'当前片段':fmt(duration.value/1000)+' s · '+num(snapshot.value.rows.reduce((n,r)=>n+r.total,0))+' 条消息')
const base=[['平均频率','mean_hz','Hz'],['平均间隔','mean_interval_ms','ms'],['最大间隔','max_gap_ms','ms']]
const extra=[['P95 间隔','p95_ms','ms'],['P99 间隔','p99_ms','ms'],['时间倒退','backwards'],['重复时间','duplicates'],['中断 > 2.5 s','gaps_over_2500ms'],['解码错误','errors']]
const cloudTopic=ref(''),imuSource=ref('')
const gap=x=>x==null?'—':fmt(x,2)+' ms'
let cursor,waiting=false,prefetch
// Search arrival times, including simultaneous frames. No interpolation across gaps.
function countAt(events,ms){
  let a=0,b=events.length
  while(a<b){
    const i=(a+b)>>>1
    if(events[i][0]<=ms)a=i+1
    else b=i
  }
  return a
}

function traces(canvas,events,duration){
  const start=events[0][0],end=events.at(-1)[0]||duration
  const w=canvas.width=880,h=canvas.height=540
  const ctx=canvas.getContext('2d')
  const x=ms=>44+(ms-start)/Math.max(1,end-start)*(w-52)
  ctx.font='bold 22px sans-serif'
  for(const [i,key] of ['x','y','z'].entries()){
    const ys=events.map(e=>e[2].linear_acceleration[key])
    const valid=ys.filter(Number.isFinite)
    if(!valid.length)continue
    const min=Math.min(...valid),max=Math.max(...valid),mid=(min+max)/2
    const center=(i+.5)*h/3
    ctx.fillStyle='#f4f7fb';ctx.fillRect(41,center-80,w-41,160)
    ctx.fillStyle=ctx.strokeStyle=['#008676','#3465e6','#d07423'][i]
    ctx.fillText(key.toUpperCase(),5,center+8)
    ctx.lineWidth=2;ctx.beginPath()
    ys.forEach((y,j)=>{
      if(!Number.isFinite(y))return
      const method=!j||!Number.isFinite(ys[j-1])||events[j][0]-events[j-1][0]>50?'moveTo':'lineTo'
      ctx[method](x(events[j][0]),center-(y-mid)*140/Math.max(.02,max-min))
    })
    ctx.stroke()
  }
  const bg=ctx.getImageData(0,0,w,h)
  return ms=>{
    ctx.putImageData(bg,0,0)
    ctx.fillStyle='#172b49';ctx.fillRect(x(ms),0,3,h)
  }
}


function step(direction){
  const events=frames.value,ms=position.value
  const index=direction>0?countAt(events,ms):countAt(events,ms-.0001)-1
  const at=events[index]?.[0]??(direction>0?record.value.next:record.value.prev)
  if(at!=null)player.value.seek(at)
}
function issues(quality,pc,imu){
  const labels={device_gap:'间隔过长',device_duplicate:'重复时间',device_backwards:'时间倒退',
    imu_unbracketed:'IMU 未覆盖首尾',imu_internal_gap:'IMU 中间缺帧',invalid_header:'消息时间无效',
    point_clock_mismatch:'逐点时基异常',point_time_flat:'逐点时间相同'}
  const options=[]
  for(const {stream,index,reasons} of quality.issues){
    const reason=reasons.filter(x=>!x.startsWith('arrival_'))
    if(!reason.length)continue
    const isCloud=stream==='cloud',row=quality[stream].frames[index-1]
    const label=reason.map(x=>labels[x]||'逐点时间无效').join('、')
    const delta=reason.includes('device_gap')?' '+fmt(row.device_delta_ms,1)+' ms':''
    const event=(isCloud?pc:imu).events[index-1]
    const frame=(isCloud?'点云':'IMU')+' #'+((isCloud?pc:imu).offset+index)
    options.push({at:event[0],frame,label,delta,stream,index,
      priority:isCloud&&!!delta?0:1})
  }
  options.sort((a,b)=>a.priority-b.priority||a.at-b.at)

  return options
}

async function readAt(ms){
  const res=await fetch('./replay'+query+'&at='+Math.floor(ms),{signal:controller.signal,cache:'no-store'})
  const data=await res.json()
  if(!res.ok)throw Error(data.error||'录包读取失败')
  return data
}
function retry(){
  note.value=''
  if(!record.value||position.value===retryAt.value)update(retryAt.value)
  else player.value.seek(retryAt.value)
}
function install(data){
  record.value=data
  snapshot.value={rows:data.streams.map(s=>({...s,frames:0,origin:[item.id],publishers:['rosbag2']}))}
  cursor=imu.value?.events.length?traces(canvas.value,imu.value.events,duration.value):null
  if(!cursor)imuSource.value='当前片段无雷达 IMU'
  note.value=''
}
async function update(ms){
  if(controller.signal.aborted||waiting)return
  const page=record.value
  if(!page||ms<page.begin||ms>page.end){
    waiting=true
    try{
      const next=prefetch&&ms>=page.end&&ms<page.end+4000?await prefetch:null
      prefetch=null
      const result=next||await readAt(ms)
      if(controller.signal.aborted)return
      install(result)
      if(!page&&!positions.has(item.id))position.value=pc.value?.events[0]?.[0]||0
    }catch(e){
      if(!controller.signal.aborted){
        retryAt.value=ms
        note.value=e.message
        player.value?.seek(page?.begin||0)
      }
      return
    }finally{waiting=false}
    return update(position.value)
  }
  if(!prefetch&&page.end<duration.value&&ms>page.end-1200)prefetch=readAt(page.end+1).catch(()=>null)
  const {start:epoch,quality}=record.value
  const rows=snapshot.value.rows
  const cloud=pc.value,accel=imu.value
  for(const row of rows){
    const n=row.frames=countAt(row.events,ms)
    const event=row.events[n-1]
    row.sample=event?.[2];row.last_size=event?.[1]
    row.last_wall=event?(epoch+event[0])/1000:null
  }
  if(tab.value!==0)snapshot.value={rows}
  if(cloud?.events.length){
    const n=cloud.frames||1
    scan.value=quality?.cloud.frames[cloud.frames-1]
    frame.value=n+cloud.offset
    cloudTopic.value=(cloud.frames?'第 '+frame.value+' / '+cloud.total+' 帧':'首帧预览')+'　·　'+fmt(cloud.events[n-1][0]/1000,3)+' s'
    point.value={topic:cloud.topic,frame:cloud.frame,frames:frame.value,url:'./replay-cloud'+query+'&frame='+frame.value}
  }else{
    point.value=null
    scan.value=null
    cloudTopic.value=''
  }
  if(cursor){
    cursor(ms)
    const a=accel.sample?.linear_acceleration
    imuSource.value=a?['x','y','z'].map(k=>k.toUpperCase()+' '+fmt(a[k],3)).join('　　'):'等待首帧'
  }
}
watch(tab,()=>{
  side.value.scrollTop=0
  snapshot.value={rows:snapshot.value.rows}
})
if(item.hasLidar!==false && item.mode!=='grid'){
  watch(position,update)
  onMounted(()=>update(position.value))
}
onBeforeUnmount(()=>{
  positions.set(item.id,position.value)
  controller.abort()
})
</script>

<template>
<div id="playback" :class="{wide}">
  <div id="playTools">
    <div v-if="item.mode==='grid'" id="selectBag"><SvgIcon name="map"/>现场栅格 · 平面预演</div>
    <div v-else id="selectBag">
      <label class="bagPicker" :title="'切换录包 · '+item.name">
        <SvgIcon name="data"/><span>{{ item.name }}</span><SvgIcon name="up" :size="14" style="transform:rotate(180deg)"/>
        <select id="bag" aria-label="本地录包" :value="item.id" @change="$emit('show','#view/'+$event.target.value)">
          <option v-for="bag in bags" :key="bag.id" :value="bag.id">{{ bag.name }}</option>
        </select>
      </label>
    </div>
    <span class="historySource" :title="item.originNote">{{ sourceLabel(item) }} · 只读回放</span>
    <div id="pointOptions">
    <Button variant="ghost" size="icon-sm" class="ws-tool" :title="wide?'显示分析面板':'收起分析面板'" aria-label="切换分析面板" :aria-expanded="!wide" @click="wide=!wide"><SvgIcon name="fold"/></Button>
    </div>
  </div>
  <TraceReview v-if="item.hasLidar===false || item.mode==='grid'" :id="item.id" v-model="position"/>
  <template v-else>
  <div id="playScene">
    <Cloud replay :visible="!!record" :point="point"/>
    <footer id="cloudTopic">{{ cloudTopic }}</footer>
    <div v-if="note||!record" class="sub" role="status">
      <template v-if="note"><span id="note">{{ note }}</span> <Button variant="outline" size="sm" @click="retry">重试</Button></template>
      <span v-else id="origin">正在读取录包…</span>
    </div>
  </div>
  <aside id="playSide" ref="side">
    <div class="ws-switch" id="analysisTabs" role="group" aria-label="录包分析">
      <Button variant="ghost" size="sm" v-for="(label,i) in ['数据','话题','质量']" :key="label" :aria-pressed="tab===i" :disabled="!record" @click="tab=i">{{ label }}</Button>
    </div>
      <div id="bagSummary" :hidden="tab!==0">
<div class="kpis">
<section><small>点云帧数</small><strong id="topics">{{ num(pc?.total) }}</strong></section>
<section><small>雷达 IMU 帧数</small><strong id="throughput">{{ num(imu?.total) }}</strong></section>
<section><small>点云均值 · Hz</small><strong id="rate">{{ fmt(pc?.mean_hz) }}</strong></section>
<section><small>录制时长 · s</small><strong id="battery">{{ fmt(record?.duration/1000) }}</strong></section>
<section><small>IMU 均值 · Hz</small><strong id="alarm">{{ fmt(imu?.mean_hz) }}</strong></section>
</div>
</div>
      <div id="signals" :hidden="tab!==0">
<div id="imuPanel"><div class="bar"><h2 id="imuTitle">雷达 IMU 加速度</h2><div class="legend">独立刻度 · m/s²</div></div>
<canvas ref="canvas" :hidden="!imu?.events.length" id="imu" width="600" height="140"></canvas><footer id="imuSource">{{ imuSource }}</footer></div>
</div>

    <div id="topicPane" :hidden="tab!==1">
      <TopicDiagnostics :state="snapshot" :runtime="runtime"/>
    </div>
    <div id="inspection" :hidden="tab!==2">
      <div id="timing" v-if="quality">
        <div class="qHeading">
          <strong id="continuity" :data-state="!quality.sufficient?'unknown':quality.continuous?'good':'warn'">
            <SvgIcon :name="!quality.sufficient?'clock':quality.continuous?'checked':'warning'"/>
            {{ !quality.sufficient?'样本不足':quality.continuous?'设备时间连续':'设备时间不连续' }}
          </strong>
          <span id="qRange">{{ range }}</span>
        </div>
        <div id="coverage">
          <div><span>最大点云间隔</span><div><b id="qMax">{{ fmt(quality.cloud.device.max_gap_ms,1) }}</b>
            <small v-if="quality.cloud.device.max_gap_ms!=null">ms</small></div></div>
          <div><span>IMU 覆盖</span><div><b id="qCovered">{{ quality.cloud.count?num(quality.covered):'—' }}</b>
            <small id="qCount" v-if="quality.cloud.count">/ {{ num(quality.cloud.count) }} 帧</small></div></div>
        </div>
        <div id="qIssues" v-if="options.length">
          <div class="qHeading"><h3>异常定位</h3><span id="qIssueCount">{{ options.length }} 处</span></div>
          <div id="issue" role="group" aria-label="跳转到异常并暂停">
            <button v-for="o in options" :key="o.frame" :aria-current="(o.stream==='cloud'?pc:imu)?.frames===o.index"
              :title="o.frame+' · '+o.label+o.delta+' · '+fmt(o.at/1000,3)+' s'" @click="player.seek(o.at)">
              <b>{{ o.frame }}</b><span>{{ o.label }}</span><small v-if="o.delta">{{ o.delta }}</small><SvgIcon name="next" :size="14"/>
            </button>
          </div>
        </div>
        <div id="scanTime" v-if="scan">
          <div class="qHeading"><h3 id="qFrame">点云 #{{ frame }}</h3>
            <span id="qImu" :data-state="scan.imu_covered?'good':'unknown'">{{ scan.imu_covered?'IMU 已覆盖':scan.issues?.some(k=>k.startsWith('imu_'))?'IMU 覆盖不足':'IMU 未知' }}</span>
          </div>
          <dl>
            <div><dt>设备间隔</dt><dd id="qDevice">{{ gap(scan.device_delta_ms) }}</dd></div>
            <div><dt>到达间隔</dt><dd id="qArrival">{{ gap(scan.arrival_delta_ms) }}</dd></div>
            <div><dt>逐点时间</dt><dd id="qPoints">{{ scan.point_range_ns?scan.point_range_ns.map(t=>fmt(t/1e9,6)).join(' – ')+' s':'—' }}</dd></div>
          </dl>
        </div>
      </div>
      <div id="qStats">
        <div class="qHeading"><h3>采样统计</h3><span id="qScope">{{ runtime }}</span></div>
        <table aria-label="按到达时间统计">
          <thead><tr><th>到达时间</th><th>点云</th><th>IMU</th></tr></thead>
          <tbody v-for="(metrics,i) in [base,extra]" :key="i" :id="i?'qExtra':'qBase'" :hidden="i===1&&!more">
            <tr v-for="[label,key,unit] in metrics" :key="key">
              <th scope="row">{{ label }}<small v-if="unit">{{ unit }}</small></th>
              <td v-for="(stream,j) in [pc,imu]" :key="j" :title="stream?.topic">{{ unit?fmt(stream?.[key]):num(stream?.[key]) }}</td>
            </tr>
          </tbody>
        </table>
        <Button variant="outline" size="sm" id="qMore" :aria-expanded="more" aria-controls="qExtra" @click="more=!more">{{ more?'收起统计':'更多统计' }}<SvgIcon name="up" :size="14"/></Button>
      </div>
    </div>
  </aside>
  <Timeline ref="player" v-if="record" v-model="position" :duration="duration" :tracks="tracks" @step="step"
    :previous-disabled="position<=(frames[0]?.[0]??0)&&record.prev==null"
    :next-disabled="position>=(frames.at(-1)?.[0]??duration)&&record.next==null"/>
  <div v-else class="transportPending">{{ item.seconds!=null?'录制时长 '+fmt(item.seconds)+' s':'' }}</div>
  </template>
</div>
</template>

<style scoped>
#selectBag .bagPicker{min-width:0;background:var(--field)}
#selectBag .bagPicker span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:38vw}
#playTools .historySource{font-size:12px;background:var(--field);border-radius:6px;padding:4px 8px}
#playSide #analysisTabs{padding:3px;border-radius:9px}
#playSide #analysisTabs button{border-radius:6px}
</style>
