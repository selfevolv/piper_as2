<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed,inject,nextTick,ref,shallowRef,watch} from 'vue'
import {SvgIcon,sensorRequest} from '../../app/workspace.js'
import {bytes,group} from './library.js'
import {patrolAction} from '../../navigation/patrol/patrolStore.js'
import {activityAction} from '../replay/activities.js'

const props=defineProps({storage:Object,revision:Number,items:Array,scenes:Array})
const emit=defineEmits(['notify','refresh'])
const layout=inject('layout')
const dialog=ref(),input=ref(),files=ref(),folders=ref()
const op=ref(''),rows=shallowRef([]),value=ref(''),keep=ref(false)
const busy=ref(false),error=ref(''),progress=ref(''),groups=ref(new Map())
const sceneId=ref(''),origin=ref(''),site=ref(''),version=ref()
const related=computed(()=>{
  const ids=new Set(rows.value.map(r=>r.id))
  const links=new Set(rows.value.flatMap(r=>r.related||[]))
  return props.items.filter(r=>!ids.has(r.id)&&links.has(r.id))
})
const labels={classify:'归类场景与来源',rename:'重命名',import:'导入数据',export:'导出数据',trash:'移入回收站',restore:'恢复',purge:'永久删除',configure:'数据与存储'}
const accept=computed(()=>({classify:'保存归类',import:'确认导入',export:'导出',configure:'保存',rename:'保存'})[op.value]||labels[op.value])
const canSubmit=computed(()=>{
  if(busy.value)return false
  if(op.value==='import')return !!groups.value.size
  if(op.value==='rename'||op.value==='configure')return !!value.value.trim()
  if(op.value==='classify')return sceneId.value==='@new'?!!site.value.trim():!!(origin.value||sceneId.value)
  return true
})
const name=computed(()=>rows.value.length>1?rows.value.length+' 项资源':rows.value[0]?.name)
const total=list=>bytes(list.reduce((sum,x)=>sum+(x.size||0),0))
const formats=computed(()=>{
  const r=rows.value[0]
  if(rows.value.length!==1||group(r)!=='file')return {}
  if(r.type==='bag')return {imu:'IMU · CSV',ply:'点云 · PLY',pcd:'点云 · PCD',quality:'质量报告 · JSON'}
  if(r.type==='sim')return {track:'轨迹 · CSV',params:'实验参数 · JSON',stats:'运行指标 · JSON'}
  return {...(r.hasGrid?{grid:'栅格 · '+r.format,metadata:'地图属性 · JSON'}:{}),
    ...(r.cloudFormat?{[r.cloudFormat]:'点云 · '+r.cloudFormat.toUpperCase()}:{})}
})
function open(operation,selected=[]){
  if(operation==='purge'&&!selected.length)return
  op.value=operation
  rows.value=selected
  version.value=props.revision
  site.value=sceneId.value=origin.value=''
  error.value=progress.value=''
  groups.value.clear()
  keep.value=false
  value.value=operation==='rename'?name.value.replaceAll(':','-'):operation==='configure'?props.storage.path:'raw'
  dialog.value.showModal()
  nextTick(()=>input.value?.select())
}
defineExpose({open})
function add(list){
  for(const file of list){
    const key=/\.zip$/i.test(file.name)?file.name.slice(0,-4):file.webkitRelativePath?.split('/')[0]||
      (/\.(ply|pcd)$/i.test(file.name)?file.name.slice(0,100):'本地导入')
    if(!groups.value.has(key))groups.value.set(key,[])
    groups.value.get(key).push(file)
  }
}
const jobs=new Set()
watch(()=>layout.tasks,tasks=>{
  for(const task of tasks||[]){
    if(!jobs.has(task.id)||['处理中','等待'].includes(task.phase))continue
    jobs.delete(task.id)
    if(task.download){
      const link=document.createElement('a')
      link.href=task.download
      link.download=''
      link.click()
    }
    emit('refresh')
    emit('notify',task.error||task.title+' · '+task.phase)
  }
},{deep:true})
async function send(payload){
  const result=await sensorRequest('./resources',payload)
  if(result.id){
    jobs.add(result.id)
    emit('notify','任务已加入队列')
  }else emit('refresh')
}
function classification(){
  const patch={}
  if(sceneId.value==='@new'){
    const title=site.value.trim()
    if(!title)throw Error('请填写场地名称')
    const existing=props.scenes.find(s=>s.name===title)
    if(existing)throw Error('该场地已存在，请从列表中选择')
    Object.assign(patch,{sceneId:'site-'+crypto.randomUUID(),scene:title})
  }else if(sceneId.value==='@none')Object.assign(patch,{sceneId:'',scene:''})
  else if(sceneId.value){
    const current=props.scenes.find(s=>s.id===sceneId.value)
    if(!current)throw Error('所选场景不可用')
    Object.assign(patch,{sceneId:current.id,scene:current.name})
  }
  if(origin.value)patch.origin=origin.value
  if(!Object.keys(patch).length)throw Error('请选择需要修改的场景或来源')
  return patch
}
async function apply(operation){
  const patch=operation==='classify'?classification():null
  const groups=new Map()
  for(const row of rows.value){
    if(patch&&!(patch.sceneId!=null&&!row.sceneLocked||patch.origin&&!row.originLocked))continue
    const key=group(row)
    if(!groups.has(key))groups.set(key,[])
    groups.get(key).push(row)
  }
  if(!groups.size)throw Error('所选字段已有原始记录，无法修改')
  // The patrol store checks references and revision in one transaction, before any files are touched.
  const done=new Set()
  try{
    for(const key of ['patrol','activity','file','slam']){
      const batch=groups.get(key)
      if(!batch)continue
      if(key==='patrol')await patrolAction(operation,batch,version.value,value.value)
      else if(key==='activity')await activityAction(operation,batch,patch||value.value)
      else if(key==='slam'){
        if(operation!=='export')throw Error('导航场景地图仅供查看与导出')
        for(const row of batch){
          const a=document.createElement('a')
          a.href='./scene-maps?export=1&id='+encodeURIComponent(row.id)
          a.download=''
          a.click()
        }
      }else{
        const ids=batch.map(x=>x.id)
        const extra={rename:{name:value.value},export:{format:value.value},purge:{confirm:ids},classify:patch}
        await send({op:operation,ids,...extra[operation]})
      }
      for(const row of batch)done.add(row.id)
    }
  }catch(e){
    if(!done.size)throw e
    rows.value=rows.value.filter(r=>!done.has(r.id))
    emit('refresh')
    throw Error('已处理 '+done.size+' 项。剩余资源未处理，'+e.message)
  }
  if(operation!=='export'&&!groups.has('file'))emit('refresh')
}
async function submit(operation){
  if(!canSubmit.value)return
  busy.value=true
  error.value=''
  try{
    if(operation==='import'){
      if(!groups.value.size)throw Error('请选择资源文件')
      for(const [name,list] of groups.value){
        const upload=crypto.randomUUID().replaceAll('-','')
        for(const file of list){
          progress.value='正在复制 '+file.name
          const response=await fetch('./resources/upload?id='+upload+'&name='+encodeURIComponent(file.name),{method:'POST',body:file})
          if(!response.ok)throw Error((await response.json()).error)
        }
        await send({op:'import',upload,name,keep:keep.value})
        groups.value.delete(name)
      }
    }else if(operation==='configure'){
      if(value.value!==props.storage.path)await send({op:'configure',path:value.value})
    }else await apply(operation)
    dialog.value.close()
  }catch(e){error.value=e.message}
  finally{busy.value=false;progress.value=''}
}
</script>

<template>
<dialog ref="dialog" class="ws-modal dcModal" :aria-label="labels[op]" @cancel="busy&&$event.preventDefault()">
  <div class="ws-heading"><h2>{{ labels[op] }}</h2>
    <Button variant="ghost" size="icon-sm" class="ws-tool" aria-label="关闭" :disabled="busy" @click="dialog.close()"><SvgIcon name="close"/></Button>
  </div>
  <template v-if="op==='import'">
    <div class="dcDrop" @dragover.prevent @drop.prevent="add($event.dataTransfer.files)">
      <div role="status">{{ progress||(groups.size?'已选择 '+groups.size+' 组资源':'拖入录包、地图、点云或仿真记录') }}</div>
      <input type="file" hidden multiple ref="files" @change="add(files.files);files.value=''">
      <input type="file" hidden multiple webkitdirectory ref="folders" @change="add(folders.files);folders.value=''">
      <Button variant="outline" size="sm" class="ws-action" :disabled="busy" @click="files.click()">选择文件</Button>
      <Button variant="outline" size="sm" class="ws-action" :disabled="busy" @click="folders.click()">选择文件夹</Button>
    </div>
    <div v-for="[key,list] in groups" :key="key" class="dcLine">
      <span>{{ key }} · {{ list.length }} 个文件</span><small>{{ total(list) }}</small>
      <Button variant="ghost" size="icon-sm" class="ws-tool" aria-label="移除" :disabled="busy" @click="groups.delete(key)"><SvgIcon name="close"/></Button>
    </div>
    <label class="dcDuplicate"><input type="checkbox" v-model="keep" :disabled="busy"> 同名时保留两份</label>
  </template>
  <template v-else-if="op==='configure'">
    <b>新资源存储目录</b><input class="ws-field" ref="input" aria-label="存储目录" v-model="value">
    <dl><dt>资源占用</dt><dd>{{ bytes(storage.used) }}</dd><dt>当前磁盘可用</dt><dd>{{ bytes(storage.free) }}</dd>
      <dt>索引缓存</dt><dd>{{ bytes(storage.cache) }}</dd></dl>
    <Button variant="outline" size="sm" class="ws-action" :disabled="busy" @click="submit('clear')">清理索引和导出缓存</Button>
  </template>
  <template v-else-if="op==='classify'">
    <p>{{ name }}</p>
    <label v-if="rows.some(r=>!r.sceneLocked)">归属场景
      <select class="ws-field" v-model="sceneId" aria-label="归属场景">
        <option value="">保持原样</option>
        <option v-for="s in scenes" :value="s.id" :key="s.id">{{ s.name }}</option>
        <option value="@new">新建场地…</option><option value="@none">移除手动归属</option>
      </select>
    </label>
    <input class="ws-field" v-if="sceneId==='@new'" v-model="site" maxlength="80" placeholder="输入场地名称" aria-label="场地名称"/>
    <label v-if="rows.some(r=>!r.originLocked)">数据来源
      <select class="ws-field" v-model="origin" aria-label="标明数据来源">
        <option value="">保持原样</option><option value="real">真机</option><option value="sim">仿真</option><option value="unknown">移除手动标注</option>
      </select>
    </label>
    <p class="historySource">仅修改标注，原件和地图版本保持不变。</p>
  </template>
  <input class="ws-field" v-else-if="op==='rename'" ref="input" v-model="value" maxlength="100" aria-label="显示名称" @keydown.enter="!$event.isComposing&&submit(op)">
  <template v-else-if="op==='export'">
    <b>{{ name }}</b><select class="ws-field" v-model="value" aria-label="导出格式"><option value="raw">{{ rows.every(r=>['activity','patrol'].includes(group(r)))?'记录与引用 · JSON':rows.some(r=>['activity','patrol'].includes(group(r)))?'原始文件与记录 · ZIP 和 JSON':'完整原始数据 · ZIP' }}</option>
      <option v-for="(title,key) in formats" :value="key" :key="key">{{ title }}</option></select>
  </template>
  <template v-else>
    <p>确认{{ labels[op] }}「{{ name }}」？</p>
    <b v-if="op==='purge'" class="error">将释放 {{ total(rows) }}，此操作无法撤销。</b>
    <div v-if="related.length" class="dcImpact">
      <p>{{ op==='restore'?'关联资源':'以下关联资源会保留，依赖原件的功能可能受限' }} · {{ related.length }} 项</p>
      <ul><li v-for="r in related" :key="r.id">{{ r.name }}{{r.deleted?'（在回收站）':''}}</li></ul>
    </div>
  </template>
  <div class="error" role="alert">{{ error }}</div>
  <div class="dcActions"><Button variant="outline" size="sm" class="ws-action" :disabled="busy" @click="dialog.close()">取消</Button>
    <Button size="sm" class="dcPrimary" :class="{destructive:op==='purge'}" :disabled="!canSubmit" @click="submit(op)">{{ busy?'处理中…':accept }}</Button></div>
</dialog>
</template>
