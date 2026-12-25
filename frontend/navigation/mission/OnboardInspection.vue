<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed, ref, watch, onMounted} from 'vue'
import {sensorRequest} from '../../app/workspace.js'
const props = defineProps({activeId:String, maps:Array, locked:Boolean})
defineEmits(['select'])
const report=ref(null), log=ref(null), error=ref(''), busy=ref(false)
const selected=ref(''), source=ref('nav_localization'), page=ref(0)
const sources=computed(()=>report.value?.maps.find(m=>m.id===selected.value)?.logs??report.value?.logs??[])
watch(sources,logs=>{if(!logs.includes(source.value))source.value=logs[0]||''})
const mib = n => Number.isFinite(n)?(n/1048576).toFixed(1)+' MiB':'—'
const clockSkew=ref(false)
const date = n => new Date(n*1000).toLocaleString()
watch([selected,source],()=>{log.value=null;error.value=''})
async function query(readLog=false, index=page.value) {
  if(busy.value)return
  busy.value=true
  error.value=''
  log.value=null
  try {
    const params = new URLSearchParams(readLog?{mapId:selected.value,source:source.value}:{page:index})
    const data=await sensorRequest('/api/navigation/inspect?'+params,undefined,5500)
    if(readLog)log.value=data
    else {
      clockSkew.value=Math.abs(data.clock-Date.now()/1000)>60
      report.value=data
      page.value=index
      selected.value=data.maps.find(m=>m.id===props.activeId)?.id||data.maps[0]?.id||''
    }
  } catch(e){error.value=e.message}
  finally{busy.value=false}
}
onMounted(()=>query(false,0))
</script>
<template>
 <div class="inspection">
  <div class="tools"><strong>系统资源</strong><Button size="sm" variant="outline" type="button" :disabled="busy" @click="query(false,0)">刷新机载信息</Button></div>
  <span v-if="busy" role="status"> 正在读取…</span>
  <p v-if="error" role="alert">{{error}}</p>
  <template v-if="report">
   <dl>
    <div><dt>运行时间</dt><dd>{{Math.floor(report.uptime/60)}} 分钟</dd></div>
    <div><dt>1 分钟负载</dt><dd>{{report.load}}</dd></div>
    <div><dt>可用内存</dt><dd>{{mib(report.memory)}}</dd></div>
    <div><dt>剩余磁盘</dt><dd>{{mib(report.free)}}</dd></div>
   </dl>
   <p>机载时间 {{date(report.clock)}} <strong v-if="clockSkew">与电脑时间相差超过一分钟，日志按机载时间显示</strong></p>
   <strong>机载地图 · {{report.total}} 张</strong>
   <div v-for="item in report.maps" :key="item.id" class="entry">
    <label><input v-model="selected" type="radio" :disabled="busy" :value="item.id">
     {{item.name||item.id}} {{item.id===activeId?'（当前）':''}}</label>
    <small>{{item.id.slice(0,8)}} · {{mib(item.bytes)}} · {{item.missing.length?'缺少 '+item.missing.join('、'):'栅格、点云及元数据齐备'}}</small>
    <Button size="sm" variant="outline" v-if="maps.some(m=>m.id===item.id)" type="button" :disabled="locked||busy" @click="$emit('select',item.id)">选为巡检地图</Button>
    <small v-else-if="maps.length">本地无同 ID 地图</small>
   </div>
   <template v-if="report.total>8">
    <Button size="sm" variant="outline" type="button" :disabled="busy||!page" @click="query(false,page-1)">上一页</Button>
    <Button size="sm" variant="outline" type="button" :disabled="busy||(page+1)*8>=report.total" @click="query(false,page+1)">下一页</Button>
   </template>
   <div v-if="selected&&sources.length" class="tools">
    <label>日志来源 <select v-model="source" :disabled="busy"><option v-for="name in sources" :key="name">{{name}}</option></select></label>
    <Button size="sm" variant="outline" type="button" :disabled="busy" @click="query(true)">读取所选地图日志</Button>
   </div>
   <small v-else-if="selected">此地图暂无机载日志</small>
   <template v-if="log">
    <small>最后写入 {{date(log.modified)}} · 最近最多 12 行</small>
    <pre>{{log.text||'暂无可显示的记录'}}</pre>
   </template>
  </template>
 </div>
</template>
<style scoped>
.inspection{min-width:0;overflow-wrap:anywhere;font-size:14px}
.tools{display:flex;gap:8px;flex-wrap:wrap;align-items:center;justify-content:space-between}
dl{display:grid;grid-template-columns:1fr 1fr;gap:8px}
dl div{background:var(--field);border-radius:9px;padding:10px}
dt,small{color:var(--muted)}
dd{margin:4px 0 0;font-weight:600}
small{display:block;font-size:13px}
.entry,.tools{margin-bottom:14px}
p{margin-bottom:20px}

.entry{display:flex;gap:6px;align-items:center;flex-wrap:wrap;padding:8px 0;border-bottom:1px solid var(--edge)}
strong{display:inline;font-size:15px}
pre{white-space:pre-wrap;max-height:220px;overflow:auto;background:#101925;color:#d9eee7;padding:10px;border-radius:6px}
</style>
