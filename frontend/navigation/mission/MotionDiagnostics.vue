<script setup>
import {computed,ref,watch,onMounted,onBeforeUnmount} from 'vue'
import {Activity,History} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'

const props=defineProps({state:{type:Object,required:true},compact:Boolean,showBody:{type:Boolean,default:true}})
const emit=defineEmits(['inspect'])
const history=ref(false)

const elapsed=ref(0)
let received=performance.now(), timer
watch(()=>props.state,(state,old)=>{
  received=performance.now()
  elapsed.value=0
  if(!state.lastMotion || state.epoch!==old.epoch || state.phase!==old.phase)history.value=false
})
onMounted(()=>{timer=setInterval(()=>{elapsed.value=(performance.now()-received)/1000},500)})
onBeforeUnmount(()=>clearInterval(timer))

// Older onboard releases report a separate final output.
const legacy=computed(()=>Object.hasOwn(motion.value||{},'output'))
const channels=computed(()=>[
  ['nav','控制器','/cmd_vel_nav'],
  ['smooth','平滑器',legacy.value?'/cmd_vel_smoothed':'/cmd_vel'],
  ...(legacy.value?[['output','防碰撞后','/cmd_vel']]:[]),
  ['published','底盘请求','/api/sport/request · Move'],
  ['body','机身实测','rt/sportmodestate']
])
const actions={none:'无干预',stop:'停车',slowdown:'减速',approach:'接近保护',limit:'限速',unknown:'未知'}
const phases={stopped:'任务终止',paused:'任务暂停',interrupted:'任务中断',failed:'未完成',arrived:'已到达'}
const motion=computed(()=>history.value?props.state.lastMotion:props.state.motion)
const offline=computed(()=>!history.value&&!props.state.connected)
const details=computed(()=>Boolean(!props.compact&&!offline.value&&(motion.value||props.state.bodyVelocity)))
const running=computed(()=>history.value||props.state.phase==='running')
// Only a display freshness indicator. The body stream has its own receive time.
const seconds=value=>Number.isFinite(value)&&value>=0?value:Infinity
const lag=computed(()=>history.value?0:seconds(props.state.age)+elapsed.value)
const age=(sample,body=false)=>seconds(sample?.age)+(body?elapsed.value:lag.value)
const duration=t=>Number.isFinite(t)?t.toFixed(1)+' 秒':'时间未知'
const velocity=v=>Number.isFinite(v)?v.toFixed(3):'—'
const rows=computed(()=>channels.value.filter(([key])=>key!=='body'||!history.value).map(([key,label,topic])=>{
  const body=key==='body'
  const sample=body?props.state.bodyVelocity:motion.value?.[key]
  const delay=age(sample,body)
  const v=sample?.v
  const missing=!Array.isArray(v)||!Number.isFinite(v[0])||!Number.isFinite(v[1])||(!body&&!Number.isFinite(v[2]))
  const status=offline.value?'断连':missing?'未收到':delay>2?'过期':''
  const counts=sample&&!body?`${sample.nonzero}/${sample.count}`:'—'
  return {key,label,topic,v,status,counts,delay,nonzero:!status&&v.some(x=>Number.isFinite(x)&&x!==0)}
}))
const body=computed(()=>rows.value.find(row=>row.key==='body'))
const speed=computed(()=>body.value&&!body.value.status?body.value.v:null)
const drive=computed(()=>{
  const sample=motion.value?.drive
  if(offline.value)return '断连'
  if(!sample)return '未收到'
  if(age(sample)>2)return '过期'
  if(sample.error)return sample.error
  if(!sample.enabled)return '未授权'
  return sample.matched?'授权匹配':'授权不匹配'
})
const collision=computed(()=>{
  const event=motion.value?.collision
  if(offline.value)return '断连'
  if(!event)return '未收到变化报告'
  return [actions[event.action]||'未知',event.zone,duration(age(event))+'前'].filter(Boolean).join(' · ')
})
const summary=computed(()=>{
  if(offline.value)return '设备未连接'
  if(!motion.value)return props.state.epoch?'当前机载版本未提供速度诊断':'等待机载状态'
  if(lag.value>2)return '机载快照已过期'
  if(!running.value)return ''
  const [published,body]=rows.value.slice(channels.value.length-2)
  for(const row of rows.value.slice(0,channels.value.length-2)){
    if(row.status)return row.label+'信号'+row.status
    if(!row.nonzero){
      const event=motion.value.collision
      if(row.key==='output'&&event?.action==='stop'&&age(event)<=2){
        return '平滑器有速度，防碰撞后为零 · 近期停车事件 '+(event.zone||'')
      }
      return row.label+'当前为零'
    }
  }
  if(drive.value!=='授权匹配')return '驱动 · '+drive.value
  if(published.status)return '底盘请求记录'+published.status
  if(!published.nonzero)return '底盘请求当前为零'
  if(!body)return '已记录非零底盘请求'
  if(body.status)return '机身实测信号'+body.status
  return details.value?'底盘请求已发布':''
})
</script>

<template>
  <section v-if="!compact||showBody||summary" class="diagnostics" :aria-label="compact?'实时速度':'速度诊断'">
    <header v-if="!compact||showBody"><strong><Activity :size="18"/>{{history?'速度快照':showBody?'机身速度':'运动链路'}}</strong>
      <Button v-if="!compact&&state.lastMotion" variant="ghost" :size="history?'sm':'icon-sm'" :title="history?'返回实时':'上次快照'" :aria-label="history?'返回实时':'上次快照'" @click="history=!history"><History/>{{history?'返回实时':''}}</Button>
    </header>
    <p v-if="history">冻结快照 · {{phases[motion.phase]||motion.phase}} · {{new Date(motion.completedAt).toLocaleString()}}</p>
    <div v-else-if="showBody" class="metrics">
      <div><div><b>{{speed?velocity(Math.hypot(speed[0],speed[1])):'—'}}</b> m/s</div><span>移动速度</span></div>
      <div><div><b>{{velocity(speed?.[2])}}</b> rad/s</div><span>转向速度</span></div>
    </div>
    <p v-if="body?.status&&!offline&&!summary.includes('机身实测')" class="muted">机身实测信号{{body.status}}</p>
    <p v-if="summary" role="status">{{summary}} <Button v-if="compact" size="xs" variant="ghost" @click="emit('inspect')">查看诊断</Button></p>
    <div class="breakdown" v-if="details">
      <table aria-label="各层速度">
        <thead><tr><th>来源</th><th>前向</th><th>侧向</th><th>转向</th></tr></thead>
        <tbody>
          <tr v-for="row in rows" :key="row.key" :title="row.topic">
            <th scope="row">{{row.label}}</th>
            <td v-if="row.status" colspan="3" class="muted">{{row.status}}</td>
            <template v-else>
              <td v-for="i in 3" :key="i">{{velocity(row.v[i-1])}}</td>
            </template>
          </tr>
        </tbody>
      </table>
      <p>移动 m/s · 转向 rad/s</p>
      <div v-if="motion" class="signals">
        <span>驱动</span><b>{{drive}}</b>
        <template v-if="legacy"><span>防碰撞事件</span><b>{{collision}}</b></template>
      </div>
      <details>
        <summary>采样说明</summary>
        <table aria-label="采样统计">
          <thead><tr><th>来源</th><th>距采样</th><th>非零/总</th></tr></thead>
          <tbody>
            <tr v-for="row in rows" :key="row.key">
              <th scope="row">{{row.label}}</th>
              <td>{{Number.isFinite(row.delay)?duration(row.delay):'—'}}</td>
              <td>{{row.counts}}</td>
            </tr>
          </tbody>
        </table>
        <p>各层独立采样，超过 2 秒标记过期。实际运动以机身实测为准。</p>
        <p v-for="row in rows" :key="row.key">{{row.label}} · {{row.topic}}</p>
        <p>开始或继续巡检时重新计数。<span v-if="legacy">防碰撞仅在状态变化时上报。</span></p>
      </details>
    </div>
  </section>
</template>

<style scoped>
.navigationPanel .diagnostics{border-top:1px solid var(--edge);padding-top:14px}
.diagnostics{background:transparent;border:0;font-size:14px;color:var(--muted);font-variant-numeric:tabular-nums}
.navigationPanel>.diagnostics{margin-top:auto}
header{background:transparent;border:0;padding:0;display:flex;align-items:center;gap:8px;font-size:16px;color:var(--ink)}
header strong{display:flex;align-items:center;gap:8px;font-size:inherit;margin-right:auto}
.metrics{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:12px 0 4px}
.metrics>div{border-radius:10px;background:var(--field);padding:12px 14px}
.metrics b{font-size:24px;letter-spacing:-.03em;font-weight:600;margin-right:3px}
.metrics span{display:block;margin-top:3px}
p{margin:7px 0;line-height:1.5}

.breakdown{overflow-x:auto;padding-top:6px}
table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:14px}
thead{position:static}
table :is(th,td){font-weight:400;text-align:right;padding:5px 0;border:0;border-bottom:1px solid var(--edge);background:transparent}
th{color:var(--muted)}
th:first-child{text-align:left}
td,b{color:var(--ink);font-weight:500}
.muted{color:var(--warning,#866025)}
.signals{display:grid;grid-template-columns:auto 1fr;gap:6px;margin:10px 0}
b{text-align:right}
summary{color:var(--nav-accent);cursor:pointer}
</style>
