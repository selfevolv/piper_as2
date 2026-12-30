<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed,ref,watch,nextTick} from 'vue'
import {useClipboard} from '@vueuse/core'
import {SvgIcon} from '../../app/workspace'
import {hasDifferences,serviceState} from './orin'

const props=defineProps({service:Object,mode:String,busy:Boolean,unavailable:Boolean})
defineEmits(['close','read','history'])
const versions=computed(()=>[
  ['running','运行版本'],['installed','机载版本'],['local','本地版本'],['previous','上一版本']
].filter(([key])=>key!=='running'||props.service.unit))
const process=computed(()=>props.service.evidence?.match(/^PID (\d+) · (.+)$/))
const {copy,copied}=useClipboard({legacy:true})
const copying=ref(''),copyError=ref(false)
async function copyVersion(key){
  copying.value=key
  copyError.value=false
  try{await copy(props.service[key])}catch{copyError.value=true}
}
const result=ref(null)
watch(()=>props.busy,async busy=>{
  if(!busy&&props.mode){
    await nextTick()
    result.value?.scrollIntoView({block:'nearest'})
  }
})
</script>

<template>
  <aside aria-label="服务详情">
    <div class="heading">
      <h2>{{service.label}}{{service.unit?'服务':''}}</h2>
      <Button variant="ghost" size="icon-sm" aria-label="关闭服务详情" title="关闭服务详情" @click="$emit('close')"><SvgIcon name="close" :size="19"/></Button>
    </div>
    <span class="service-state" :class="service.unit&&service.state">{{serviceState(service)}}</span>
    <template v-if="service.versioned">
      <h3>版本信息</h3>
      <dl>
        <template v-for="[key,label] in versions" :key="key">
          <dt>{{label}}</dt>
          <dd>
            <div>
              <code v-if="service[key]">{{service[key]}}</code>
              <span v-else :class="{pending:key==='running'&&service.unit}">待确认</span>
              <small v-if="key==='running'&&service.running&&service.active_match!==true" :class="{pending:service.active_match===false}">
                {{service.active_match==null?'与机载版本未核对':'与机载不同'}}
              </small>
              <small v-if="key==='local'&&service.local&&service.match!==true" :class="{changed:service.match===false}">
                {{service.match==null?'与机载版本未核对':'与机载不同'}}
              </small>
            </div>
            <Button variant="ghost" size="icon-sm" v-if="service[key]" :aria-label="'复制'+label" :title="'复制'+label" @click="copyVersion(key)">
              <SvgIcon v-if="copying===key&&copied" name="checked"/>
              <svg v-else aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6">
                <rect x="3" y="7" width="14" height="14" rx="2"/><path d="M7 7V5q0-2 2-2h10q2 0 2 2v10q0 2-2 2h-2"/>
              </svg>
            </Button>
          </dd>
        </template>
      </dl>
      <small v-if="copyError" role="alert">无法访问剪贴板，请选中版本号复制</small>
      <small v-if="service.rollback">{{service.rollback}}</small>
    </template>
    <template v-if="service.unit||service.evidence||service.profile">
      <h3>进程信息</h3>
      <dl>
        <template v-if="process"><dt>PID</dt><dd>{{process[1]}}</dd></template>
        <template v-if="service.unit"><dt>服务名称</dt><dd>{{service.unit}}</dd></template>
        <template v-if="service.evidence"><dt>{{process?'启动路径':'进程证据'}}</dt><dd>{{process?.[2]||service.evidence}}</dd></template>
        <template v-if="service.profile"><dt>发布清单</dt><dd>{{service.profile}}</dd></template>
      </dl>
    </template>
    <div v-if="service.error" class="issue" role="alert"><SvgIcon name="warning" :size="17"/>{{service.error}}</div>
    <div class="queries">
      <Button variant="ghost" size="sm" v-if="hasDifferences(service)" :disabled="unavailable" :aria-expanded="mode==='diff'" @click="$emit('read','diff')">
        <SvgIcon name="list"/>查看版本差异<SvgIcon name="next"/>
      </Button>
      <Button variant="ghost" size="sm" :disabled="unavailable" :aria-expanded="mode==='logs'" @click="$emit('read','logs')">
        <SvgIcon name="tasks"/>{{service.unit?'查看运行日志':'查看发布日志'}}<SvgIcon name="next"/>
      </Button>
      <Button variant="ghost" size="sm" v-if="service.versioned" :disabled="unavailable" @click="$emit('history')">
        <SvgIcon name="replay"/>查看全部部署历史<SvgIcon name="next"/>
      </Button>
    </div>
    <div v-if="mode==='diff'||mode==='logs'" ref="result" class="result" role="status">
      <span v-if="busy">正在读取…</span>
      <pre v-else-if="mode==='logs'">{{service.logs||'暂无可显示的日志'}}</pre>
      <template v-else>
        <div v-for="change in service.changes" :key="change.path">{{change.kind}} · {{change.path}}</div>
        <span v-if="!service.changes?.length">{{service.match===true?'文件一致':'暂无完整的文件差异'}}</span>
      </template>
    </div>
  </aside>
</template>

<style scoped>
aside{width:clamp(320px,29%,420px);flex:none;min-width:0;overflow:auto;background:var(--panel,white);border-left:1px solid var(--edge);padding:var(--pad);scrollbar-width:thin}
.heading,dd,.queries button,.issue{display:flex;align-items:center;gap:8px}
.heading{justify-content:space-between;margin-bottom:4px}
h3{font-size:15px;font-weight:600;margin:20px 0 10px;padding-bottom:10px;border-bottom:1px solid var(--edge)}
dl{display:grid;grid-template-columns:72px minmax(0,1fr);gap:10px 8px;align-items:baseline;margin:12px 0}
dt,small{color:var(--muted)}
dd{margin:0;min-width:0;justify-content:space-between;align-items:flex-start}
dd>div{min-width:0}
dd button{height:24px;width:24px;margin:-2px 0}
code{font:13px/1.5 Consolas,monospace;user-select:all}
small{display:block;font-size:12px;line-height:1.6}
.pending,.issue{color:var(--amber)}
.changed,.queries button[aria-expanded=true]{color:var(--link)}
.issue{margin-top:18px;border-radius:7px;padding:10px;border:1px solid color-mix(in srgb,currentColor 48%,transparent);background:color-mix(in srgb,currentColor 9%,transparent)}
.issue svg{flex:none}
.queries{margin-top:18px;border-top:1px solid var(--edge)}
.queries button{height:auto;justify-content:flex-start;padding:12px 8px;width:100%;background:none;border:0;border-bottom:1px solid var(--edge);border-radius:0}
.queries button:hover:enabled{background:var(--tint)}
.queries button svg:last-child{margin-left:auto}
.result{margin-top:14px;font-size:12px;line-height:1.7}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--surface);padding:10px;border-radius:6px}
</style>
