<script setup>
import Button from '../ui/Button.vue'
import Switch from '../ui/Switch.vue'
import Input from '../ui/Input.vue'
import {Sun, Moon, Check} from '@lucide/vue'
import {inject, ref, watch} from 'vue'
import {sensorRequest} from '../../app/workspace.js'

const props = defineProps({fold:Boolean})
const emit = defineEmits(['save','busy'])
const layout = inject('layout')
const path = ref('')
const message = ref('')
const error = ref(false)
const pending = ref('')
// TaskStatus may finish its first request after this dialog has opened.
watch(()=>layout.storage,(current,previous)=>{
  if(previous===undefined||path.value===previous)path.value=current
},{immediate:true})

async function storage(op) {
  if(pending.value)return
  pending.value=op
  emit('busy',true)
  message.value=''
  error.value=false
  try {
    const directory=path.value.trim()
    await sensorRequest('/api/archive', {op,path:directory})
    if(op==='configure')layout.storage=path.value=directory
    message.value=op==='configure'?'存储目录已更新':'索引与导出缓存已清理'
    layout.tasksVersion++
  } catch (e) {
    error.value=true
    message.value=e.name==='TimeoutError'?'请求超时，请重新打开设置核对目录':e.message
  } finally {
    pending.value=''
    emit('busy',false)
  }
}
</script>

<template>
  <fieldset>
    <legend>外观</legend>
    <div class="themes">
      <Button variant="ghost" v-for="[key,name] in [['light','浅色'],['dark','深色']]" :key="key" type="button"
        :class="key" :aria-pressed="layout.theme===key" @click="layout.theme=key">
        <span class="mini" aria-hidden="true"><i/><i/><i/></span>
        <span><Sun v-if="key==='light'"/><Moon v-else/>{{name}}<Check v-if="layout.theme===key"/></span>
      </Button>
    </div>
  </fieldset>
  <fieldset>
    <legend>工作区</legend>
    <label class="preference-row">默认折叠导航栏
      <Switch :model-value="fold" @update:model-value="emit('save','fold',$event)"/>
    </label>
    <label class="preference-row">隐藏最近工作
      <Switch :model-value="layout.hideRecent" @update:model-value="emit('save','hideRecent',$event)"/>
    </label>
  </fieldset>
  <fieldset :disabled="!!pending">
    <legend>数据与存储</legend>
    <form class="storage-setting" @submit.prevent="storage('configure')">
      <label for="storagePath">新资源存储目录</label>
      <Input id="storagePath" v-model="path" placeholder="输入本机绝对路径" :title="path"
             spellcheck="false" @input="message=''"/>
      <Button type="submit" :disabled="!path.trim()||path.trim()===layout.storage">
        {{ pending==='configure'?'保存中…':'保存目录' }}
      </Button>
    </form>
    <div class="preference-row">
      <div>索引与导出缓存<small>清理后保留录包、地图和巡检记录</small></div>
      <Button type="button" variant="outline" @click="storage('clear')">{{ pending==='clear'?'清理中…':'清理缓存' }}</Button>
    </div>
    <output :class="{failed:error}">{{ message }}</output>
  </fieldset>
</template>

<style scoped>
fieldset{min-width:0;margin:0;padding:0;border:none}
fieldset+fieldset{margin-top:12px;border-top:1px solid var(--edge);padding-top:16px}
legend{display:flex;align-items:center;gap:8px;float:left;width:100%;padding:0;margin-bottom:6px;font-size:15px;font-weight:600}

.preference-row{clear:both;display:flex;align-items:center;justify-content:space-between;gap:12px;padding:9px 0;font-size:14px;font-weight:400;color:var(--ink)}
.themes{display:grid;clear:both;grid-template-columns:1fr 1fr;gap:14px;padding:6px 0}
.themes button{display:grid;justify-content:stretch;gap:9px;height:auto;padding:5px 5px 8px;border:1px solid var(--edge);border-radius:12px;background:transparent;color:var(--ink);font-weight:500}
.themes button[aria-pressed=true]{border-color:#518fff;box-shadow:0 0 0 1px #518fff}
.themes button>span:last-child{display:flex;align-items:center;gap:7px;padding:0 7px}
.themes span>svg:nth-child(2){margin-left:auto;color:var(--accent)}
.mini{display:grid;grid-template-columns:22% 1fr 28%;gap:4px;height:74px;padding:6px;border-radius:8px;background:#e7edf6}
.mini i{background:#fff;border-radius:4px}
.mini i:first-child{background:#f2f5fa}
.mini i:first-child:before{content:'';display:block;height:8px;margin:14px 4px;background:#dfeaff;border-radius:3px}
.mini i:nth-child(2){background:linear-gradient(#14253a 48%,transparent 48% 53%,#c7d5e9 53%)}
.dark .mini{background:#101318}
.dark i{background:#242d3c}
.dark i:first-child{background:#101720}
.dark i:first-child:before{background:#1b3354}
.dark i:nth-child(2){background:linear-gradient(#182333 48%,transparent 48% 53%,#28384d 53%)}
.storage-setting{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:stretch;gap:6px 8px;clear:both;padding:8px 0;margin:0}
.storage-setting label{grid-column:1/-1;font-size:13px;color:var(--muted);font-weight:500}
.storage-setting input{cursor:text}
small{display:block;font-size:12px;color:var(--muted);margin-top:3px}
output:not(:empty){display:block;margin-top:8px;color:var(--positive);font-size:13px;overflow-wrap:anywhere}
output.failed{color:var(--danger)}
</style>
