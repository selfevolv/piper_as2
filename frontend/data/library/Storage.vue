<script setup>
import {bytes as size} from './library.js'
import {HardDrive} from '@lucide/vue'
import Input from '../../shared/ui/Input.vue'
import Button from '../../shared/ui/Button.vue'
import {computed, defineAsyncComponent, h, ref, watch} from 'vue'
import OrinOffline from '../../communication/orin/OrinOffline.vue'
import {useDevice} from '../../communication/device/device.js'
import {sensorRequest} from '../../app/workspace.js'
const ResourcePreview=defineAsyncComponent(()=>import('./ResourcePreview.vue'))

const paths={
  disk:'M5 4h14l3 10v4a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-4zM2 14h20M6 17h1m3 0h1',
  pc:'M3 4h18v13H3zM8 21h8m-4-4v4',
  refresh:'M20 11a8 8 0 1 0-2 6M20 4v7h-7',
  recordings:'M3 7l9-5 9 5-9 5zM3 7v10l9 5 9-5V7m-9 5v10',
  maps:'M3 5l6-2 6 2 6-2v16l-6 2-6-2-6 2zM9 3v16m6-14v16',
  nav:'M3 11l18-8-8 18-2-8z',
  other:'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zm10 0h6v6h-6z',
  logs:'M5 3h10l4 4v14H5zM9 11h6m-6 4h6',
  partial:'M12 3a9 9 0 1 0 9 9M12 7v5l3 2m2-11v4m-2-2h4',
  failed:'M12 3L2 20h20zM12 9v4m0 3v.2',
  copy:'M4 15V4h11v3m-7 1h12v13H8zm3 6 2 2 4-4',
  arrow:'M9 5l7 7-7 7', close:'M6 6l12 12M6 18 18 6',
  search:'M17 10A7 7 0 1 1 3 10a7 7 0 0 1 14 0zm-2 5 6 6',
}
const Icon=({name})=>h('svg',{viewBox:'0 0 24 24',width:18,height:18,fill:'none',stroke:'currentColor','stroke-width':1.7,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':true},[h('path',{d:paths[name]})])
const device=useDevice()
const props=defineProps({onboard:Boolean})
const emit=defineEmits(['show','refresh'])
const source=computed(()=>props.onboard?'orin':'local')
const confirmDialog=ref(), deleting=ref([]), downloads=ref()
const data=ref(null), loading=ref(false), error=ref(''), updated=ref('')
const offline=computed(()=>props.onboard&&!device.connected)
const local=computed(()=>source.value==='local')
const filter=ref('all'), query=ref(''), selected=ref([]), dialog=ref(), detail=ref(null)
const working=ref(''), message=ref(''), list=ref(), breakdown=ref(null)
const previewId=computed(()=>{
  const r=detail.value
  if(!r)return ''
  const id=r.copy?.split(/[\\/]/).pop()
  return id&&/^(?:as2-\d{8}T\d{6}-\d{6}Z|rosbag2_[\w.-]+|record-[a-f0-9]{12})$/.test(id)
    && !r.copy?.includes('orin-backups')?id:''
})
const references=ref(''),previewFailed=ref(false)
watch(previewId,async(id,_,cleanup)=>{
  previewFailed.value=false
  references.value=''
  if(!id)return
  let stale=false
  cleanup(()=>{stale=true})
  try{
    const maps=await sensorRequest('/sensors/maps/list')
    if(!stale)references.value=maps.filter(m=>m.dataset===id||m.source===id).map(m=>m.name||m.id).join('、')||'未发现明确引用'
  }catch{if(!stale)references.value='目录暂不可用'}
})
const busy=computed(()=>loading.value||!!working.value)
function sum(rows){return rows.reduce((a,r)=>a+r.bytes,0)}
const labels={PARTIAL:'采集不完整',FAILED:'采集失败',STOPPED:'已停止',COMPLETED:'已完成',LOCAL:'本机录包',SKIP:'暂不支持','SKIP-SQLite':'含数据库临时文件','-':'未标记'}
const rows=computed(()=>data.value.rows.map(([bytes,key,state])=>({
  bytes,key,state,...data.value.details[key],skip:state.startsWith('SKIP')
})))
const used=computed(()=>data.value.total-data.value.free)
const groups=computed(()=>{
  const items=[
    {id:'recordings',label:'采集与录制',color:'#3478f6',bytes:sum(rows.value),parts:[]},
    {id:'nav',label:local.value?'仿真与备份':'导航与运行环境',color:'#7864df',bytes:0,parts:[]},
    {id:'maps',label:'地图与定位',color:'#10a68a',bytes:0,parts:[]},
    {id:'logs',label:local.value?'索引缓存':'平台日志',color:'#e79b30',bytes:0,parts:[]}
  ]
  for(const [name,n] of Object.entries(data.value.groups)){
    const item=items[name==='maps'?2:['logs','indexes'].includes(name)?3:1]
    item.bytes+=n
    item.parts.push([name,n])
  }
  items.push({id:'other',label:'系统及其他',color:'#95a6bd',bytes:Math.max(0,used.value-sum(items)),parts:[]})
  return items
})
const filters={
  all:()=>true,partial:r=>r.state==='PARTIAL',failed:r=>r.state==='FAILED',
  copy:r=>r.copy&&!r.verified,skip:r=>r.skip
}
const suggestions=computed(()=>[
  {id:'partial',label:'未完整采集',color:'#c07b14',hint:'查看录包内容再决定是否保留'},
  {id:'copy',label:'已有本机副本',color:'#1b70d6',hint:'核对机载与本机文件是否一致'},
  {id:'failed',label:'采集失败',color:'#cf5151',hint:'检查是否仍有可用的传感器数据'}
].map(s=>({...s,rows:rows.value.filter(filters[s.id])})).filter(s=>s.rows.length))
const visible=computed(()=>rows.value.filter(r=>filters[filter.value](r)&&r.key.toLowerCase().includes(query.value.trim().toLowerCase())))
const actionable=computed(()=>visible.value.filter(r=>!r.skip&&r.version))
const picked=computed(()=>actionable.value.filter(r=>selected.value.includes(r.key)))
const newFiles=computed(()=>picked.value.filter(r=>!r.copy))
const unchecked=computed(()=>picked.value.filter(r=>r.copy&&!r.verified))
function reset(){ selected.value=[]; message.value='' }
const stale=ref(false)
const summary=computed(()=>!offline.value&&(data.value||device.storage.capacity))
const channels={wireless:'无线 SSH',ssh:'有线 SSH',rtc:'WebRTC'}

async function readInventory(response,cache){
  if(!response.headers.get('content-type')?.includes('ndjson'))return response.json()
  const reader=response.body.pipeThrough(new TextDecoderStream()).getReader()
  let text=''
  try{
    while(true){
      const chunk=await reader.read()
      if(chunk.done)throw Error('机载存储查询中断')
      text+=chunk.value
      let end
      while((end=text.indexOf('\n'))!==-1){
        const item=JSON.parse(text.slice(0,end))
        text=text.slice(end+1)
        if(item.error)throw Error(item.error)
        if(item.rows)return item
        cache.capacity=item
      }
    }
  }finally{await reader.cancel()}
}

function inventory(cache){
  if(!cache.pending){
    cache.pending=sensorRequest('/api/storage/scan/orin',{progress:true},60000,
      response=>readInventory(response,cache)).then(reply=>{
        cache.result={...reply,source:'orin'}
        cache.updated=new Date().toLocaleTimeString('zh-CN',{hour12:false})
        return cache.result
      }).finally(()=>{cache.pending=null})
  }
  return cache.pending
}

let revision=0
async function scan(){
  const next=source.value, current=++revision
  if(offline.value){
    data.value=null
    loading.value=false
    error.value=updated.value=''
    reset()
    return
  }
  const cache=device.storage
  data.value=next==='orin'?cache.result||null:null
  updated.value=next==='orin'?cache.updated||'':''
  stale.value=!!data.value
  if(next==='orin'&&!cache.pending)cache.capacity=null
  loading.value=true; error.value=''; reset()
  try{
    const reply=next==='orin'?await inventory(cache):await sensorRequest('/api/storage/scan/local',{},45000)
    if(current!==revision||next==='orin'&&cache!==device.storage)return
    data.value={...reply,source:next}
    stale.value=false
    updated.value=new Date().toLocaleTimeString('zh-CN',{hour12:false})
    filter.value='all';query.value=''
  }catch(e){if(current===revision)error.value=e.name==='TimeoutError'?'读取超时，请检查连接后刷新':e.message}
  finally{if(current===revision)loading.value=false}
}
function show(id){
  query.value='';filter.value=id;reset()
  list.value.scrollIntoView({behavior:'smooth',block:'start'})
}
function inspect(r,group=null){
  if(stale.value)return
  message.value=''; detail.value=r;breakdown.value=group
  dialog.value.showModal()
}
async function transfer(batch){
  if(busy.value||stale.value)return
  const dataset=data.value, connection=device.storage
  let done=0
  message.value=''
  try{
    const needed=sum(batch.filter(r=>!r.copy))
    if(needed){
      working.value='正在检查本机空间…'
      const {free}=await sensorRequest('/api/storage/scan/local',{},45000)
      if(needed>free){
        message.value='本机可用 '+size(free)+'，还差 '+size(needed-free)+'。请减少选择或更换存储目录。'
        return
      }
    }
    for(const r of batch){
      if(device.storage!==connection)throw Error('设备连接已切换')
      const op=r.copy?'verify':'backup'
      working.value=(r.copy?'校验':'下载')+'中 · '+(done+1)+' / '+batch.length+' · '+r.key
      const result=await sensorRequest('/api/storage/recording/'+op,{key:r.key,channel:dataset.channel,identity:dataset.identity},3600000)
      Object.assign(dataset.details[r.key],result,{verified:true})
      if(detail.value?.key===r.key)Object.assign(detail.value,result,{verified:true})
      done++
    }
    message.value=done+' 组录包已通过 SHA-256 校验，机载原件已保留'
  }catch(e){message.value='已完成 '+done+' 组。'+e.message}
  finally{
    working.value=''
    if(done){selected.value=[];emit('refresh')}
    if(connection!==device.storage)scan()
  }
}
function askDelete(batch){
  deleting.value=[...batch]
  confirmDialog.value.showModal()
}
async function removeSelected(){
  if(busy.value||stale.value||!deleting.value.length)return
  const connection=device.storage
  let count=0, failure=''
  try{
    for(const r of deleting.value){
      if(device.storage!==connection)throw Error('设备连接已切换')
      working.value='正在删除机载录包 · '+r.key
      await sensorRequest('/api/storage/delete-selected',{
        key:r.key,channel:data.value.channel,identity:data.value.identity,version:r.version,confirm:'permanently-delete-onboard'
      },45000)
      count++
    }
  }catch(e){failure=e.message}
  finally{
    confirmDialog.value.close()
    deleting.value=[];working.value=''
    connection.result=connection.capacity=null
    await scan()
    message.value='已删除 '+count+' 组机载录包。'+failure
  }
}
watch(()=>device.storage,()=>{
  if(props.onboard){
    dialog.value?.close()
    confirmDialog.value?.close()
    if(working.value){stale.value=true;data.value=null;return}
    scan()
  }
})
watch(source,()=>{dialog.value?.close();confirmDialog.value?.close();scan()},{immediate:true})
</script>
<template>
<div class="storage" :class="{disconnected:offline}">
  <div class="tools">
    <div class="switch" role="group" aria-label="存储位置">
      <Button variant="ghost" size="sm" v-for="[id,name,icon] in [['orin','机载电脑','disk'],['local','本机存储','pc']]" :key="id"
              :aria-pressed="source===id" :disabled="!!working" @click="emit('show',id==='local'?'#library':'#onboard')"><Icon :name="icon"/>{{name}}</Button>
    </div>
    <template v-if="local&&data">
      <div class="localCapacity" :title="data.location">
        <span>可用 {{size(data.free)}} · 总计 {{size(data.total)}}</span>
        <div class="meter"><i v-for="g in groups" :key="g.id" :style="{width:g.bytes/data.total*100+'%',background:g.color}" :title="g.label+' '+size(g.bytes)"/></div>
      </div>
      <Button variant="outline" size="sm" v-if="Object.keys(data.downloads||{}).length" class="outline" @click="downloads.showModal()">原始下载 · {{Object.keys(data.downloads).length}}</Button>
    </template>
    <span class="stamp" v-if="updated&&data">{{stale?'上次读取':'更新于'}} {{updated}}</span>
    <Button variant="outline" size="sm" v-if="!offline" class="outline" :title="local?'刷新存储空间和资源列表':'刷新机载存储'" :disabled="busy" @click="scan();if(local)emit('refresh')"><Icon name="refresh"/>{{loading?'读取中':'刷新'}}</Button>
  </div>
  <div v-if="error&&(local||summary)" class="notice" role="alert">{{error}}</div>
  <OrinOffline v-if="offline"/>
  <div v-else-if="!local" class="inventory">
  <div v-if="!summary" class="empty" role="status"><Icon name="disk"/>
    <span :role="error?'alert':null">{{loading?'读取中…':error||'存储暂不可用'}}</span>
    <Button variant="outline" size="sm" v-if="!loading" class="outline" @click="scan()">重试</Button>
  </div>
  <template v-else>
    <div class="block hero">
      <div class="identity">
        <HardDrive class="driveIcon" :size="42" :stroke-width="1.5"/>
        <div><h2>AS2 · Orin</h2><small>{{channels[summary.channel]||'机载固态硬盘'}}</small></div>
        <div class="capacity"><b>{{size(summary.free)}}</b> 可用<small>总容量 {{size(summary.total)}}</small></div>
      </div>
      <div v-if="data" class="meter" :aria-label="'可用 '+size(data.free)">
        <i v-for="g in groups" :key="g.id" :style="{width:g.bytes/data.total*100+'%',background:g.color}" :title="g.label+' '+size(g.bytes)"/>
      </div>
      <p v-else-if="loading" role="status">正在统计空间分布和录包…</p>
      <div v-if="data" class="legend"><span v-for="g in groups" :key="g.id"><i :style="{background:g.color}"/>{{g.label}}</span>
        <span><i style="background:#e9eef5"/>可用空间</span></div>
    </div>
  </template>
  <template v-if="data">
    <div class="columns">
      <div class="block"><h3>空间分布</h3>
        <button class="line" v-for="g in groups" :key="g.id" @click="g.id==='recordings'?show('all'):inspect(null,g)">
          <Icon :name="g.id" :style="{color:g.color}"/>{{g.label}}<span>{{size(g.bytes)}}</span><Icon name="arrow"/>
        </button>
      </div>
      <div class="block"><h3>清理建议</h3>
        <button class="line tip" v-for="s in suggestions" :key="s.id" @click="show(s.id)">
          <i :style="{color:s.color}"><Icon :name="s.id"/></i>
          <div>{{s.label}} · {{s.rows.length}} 组<small>{{s.hint}}</small></div>
          <span>{{size(sum(s.rows))}}</span><Icon name="arrow"/>
        </button>
        <p v-if="!suggestions.length">暂无待检查录包</p>
      </div>
    </div>
    <div ref="list" class="block library">
      <div class="tools"><h3>采集与录制 <small>{{visible.length}} 组 · {{size(sum(visible))}}</small></h3>
        <select aria-label="筛选录包" v-model="filter" @change="reset">
          <option value="all">全部录包</option><option value="partial">未完整采集</option><option value="failed">采集失败</option>
          <option value="copy">副本待校验</option><option value="skip">暂不处理</option>
        </select>
        <label class="search"><Icon name="search"/><Input v-model="query" aria-label="搜索录包编号" placeholder="搜索录包编号" @input="reset"/></label>
      </div>
      <div v-if="picked.length||working||message" class="batch" role="status">
        {{working||message||('已选 '+picked.length+' 组 · '+size(sum(picked)))}}
        <div v-if="picked.length&&!busy" class="actions">
          <Button size="sm" v-if="newFiles.length" class="primary" @click="transfer(newFiles)">下载到本机{{unchecked.length?' · '+newFiles.length:''}}</Button>
          <Button variant="outline" size="sm" v-if="unchecked.length" class="outline" @click="transfer(unchecked)">校验副本{{newFiles.length?' · '+unchecked.length:''}}</Button>
          <Button variant="ghost" size="sm" class="danger" @click="askDelete(picked)">删除机载数据</Button>
          <Button variant="ghost" size="icon-sm" aria-label="取消选择" @click="reset"><Icon name="close"/></Button>
        </div>
      </div>
      <div class="tableWrap"><table><thead><tr>
        <th v-if="!local"><input type="checkbox" aria-label="全选可处理录包" :disabled="busy||stale||!actionable.length" :checked="!!picked.length&&picked.length===actionable.length" @change="reset();selected=$event.target.checked?actionable.map(r=>r.key):[]"></th>
        <th>录包编号</th><th>状态</th><th>时长</th><th v-if="!local">电脑副本</th><th>大小</th><th></th>
      </tr></thead><tbody>
        <tr v-for="r in visible" :key="r.key" @click="inspect(r)">
          <td @click.stop><input type="checkbox" v-model="selected" :value="r.key" :disabled="busy||stale||r.skip||!r.version" :aria-label="'选择 '+r.key" @change="message=''"></td>
          <td><button>{{r.key}}</button></td>
          <td><span :class="r.state">{{labels[r.state]}}</span></td>
          <td>{{r.duration!=null?r.duration.toFixed(1)+' 秒':'—'}}</td>
          <td v-if="!local">{{r.verified?'已校验':r.copy?'待校验':'未找到'}}</td>
          <td>{{size(r.bytes)}}</td><td><Icon name="arrow"/></td>
        </tr>
      </tbody></table></div>
      <p v-if="!visible.length">没有符合条件的录包</p>
    </div>
  </template>
  </div>
  <dialog ref="downloads" aria-label="原始下载">
    <div class="tools"><h3>原始下载</h3><Button variant="ghost" size="icon-sm" @click="downloads.close()" aria-label="关闭下载列表"><Icon name="close"/></Button></div>
    <p>{{data?.location}}/orin-backups</p>
    <div v-for="(bytes,key) in data?.downloads" :key="key" class="line">{{key}}<span>{{size(bytes)}}</span></div>
  </dialog>
  <dialog ref="confirmDialog" aria-label="确认删除机载录包" @cancel="working&&$event.preventDefault()">
    <h2>从 AS2 机载电脑永久删除？</h2>
    <p>{{deleting.length}} 组录包 · 预计释放 {{size(sum(deleting))}}。本机文件不受影响。</p>
    <p class="danger">不会自动备份，删除后无法从机载电脑恢复。</p>
    <div class="removeList">
      <div v-for="r in deleting" :key="r.key" class="line">{{r.key}}<span>{{r.verified?'本机已校验':r.copy?'副本未校验':'未找到副本'}}</span></div>
    </div>
    <div class="actions"><Button variant="outline" size="sm" class="outline" autofocus :disabled="busy" @click="confirmDialog.close()">取消</Button>
      <Button variant="ghost" size="sm" class="danger" :disabled="busy" @click="removeSelected">{{working?'删除中…':'永久删除机载原件'}}</Button></div>
  </dialog>
  <dialog ref="dialog" aria-label="存储详情" @close="detail=null">
    <div class="tools"><h3>{{detail?'录包详情':breakdown?.label}}</h3><Button variant="ghost" size="icon-sm" aria-label="关闭详情" @click="dialog.close()"><Icon name="close"/></Button></div>
    <template v-if="detail">
      <h2>{{detail.key}}</h2>
      <p>{{size(detail.bytes)}} · {{labels[detail.state]}}</p>
      <template v-if="previewId">
        <ResourcePreview v-if="!previewFailed" :key="previewId" class="cloudPreview" base="/sensors/"
                         :item="{type:'bag',id:previewId}" interactive @error="previewFailed=true"/>
        <small>{{previewFailed?'本机点云预览暂不可用':'本机录包点云'}}</small>
        <p>本机地图引用　{{references||'正在查询…'}}</p>
      </template>
      <p v-if="detail.stamp">设备记录时间　{{new Date(detail.stamp*1000).toLocaleString('zh-CN')}}<small>设备时间仅供参考</small></p>
      <p v-if="detail.duration!=null">实际时长　{{detail.duration.toFixed(1)}} 秒</p>
      <p v-else-if="detail.planned">计划时长　{{detail.planned}} 秒</p>
      <p v-if="detail.topics?.length">传感器话题<small v-for="t in detail.topics" :key="t">{{t}}</small></p>
      <p v-if="detail.copy">电脑副本<small>{{detail.copy}}</small></p>
      <p v-if="detail.skip">录包结构未识别或存在 SQLite 临时文件，暂不处理。</p>
      <template v-else>
        <p v-if="!detail.copy">下载后自动校验。标准录包进入本机资源库，其他格式保留在原始下载中。</p>
        <Button size="sm" class="primary" :disabled="busy||stale||detail.verified" @click="transfer([detail])">{{detail.verified?'已校验':detail.copy?'校验本机副本':'下载到本机'}}</Button>
      </template>
      <p role="status" v-if="working||message">{{working||message}}</p>
    </template>
    <template v-else-if="breakdown">
      <h2>{{size(breakdown.bytes)}}</h2>
      <p v-if="breakdown.id==='other'">包含操作系统、保留空间和未单独统计的磁盘内容。</p>
      <div v-for="[name,n] in breakdown.parts" :key="name" class="line">{{name}}<span>{{size(n)}}</span></div>
    </template>
  </dialog>
</div>
</template>
<style scoped>
.storage.disconnected{display:flex;flex-direction:column;box-sizing:border-box;min-height:calc(100dvh - var(--bench-top,58px));padding-bottom:80px}
.storage>.tools{margin:0;padding:12px var(--pad);background:white;border-bottom:1px solid var(--edge);justify-content:flex-start}
.storage>.notice{margin:8px var(--pad) 0;padding:6px}
.localCapacity{min-width:210px;color:#475f7e;font-size:12px}
.localCapacity .meter{height:6px;margin:5px 0 0}
.storage .actions{display:flex;gap:12px;align-items:center;justify-content:flex-end;flex-wrap:wrap}
.storage .danger,.storage button.danger{color:#ae2e36}
.storage button.danger{border:1px solid #e6bbc0;border-radius:8px;background:#fff;padding:6px 12px;font-size:13px}
.storage button.danger:hover:not(:disabled){background:#b52531;color:#fff}
.removeList{max-height:36vh;overflow:auto;margin:12px 0 22px}
.storage .batch{flex-wrap:wrap}

.inventory{max-width:1180px;margin:auto;padding:22px clamp(16px,3vw,44px) 48px}
.storage{color:#1b2e48;font:14px/1.5 var(--ui-font);font-variant-numeric:tabular-nums}
.storage :is(button,input,select):not([data-slot]){margin:0;color:inherit;font:inherit;background:none;border:0;border-radius:0;padding:0;box-shadow:none;min-height:0}
.storage button,.tools,.switch,.identity,.line,.legend,.legend span,.search,.batch{display:flex;align-items:center;gap:8px}
.storage button:disabled{cursor:default;opacity:.6}
.storage button:hover:not(:disabled){color:#195ec6}
.storage h2,.storage h3{margin:0;padding:0;color:#13263e;border:none;line-height:1.4;font-size:18px;font-weight:650}
.storage h3{font-size:16px;margin-bottom:9px}
.storage small,.stamp,.storage p{display:block;font-size:12px;color:#66778d;line-height:1.6;margin-top:3px;font-weight:400}
.storage p{font-size:14px;margin:14px 0}
.tools{margin-bottom:16px;flex-wrap:wrap}
.switch{margin-right:auto;border-radius:10px;background:var(--field);padding:3px;gap:0;flex:none}
.switch button{padding:4px 13px;font-size:13px;font-weight:500;color:var(--muted);border-radius:8px}
.switch button[aria-pressed=true]{background:white;box-shadow:0 1px 4px #1f3d6224;color:#175cc7}
.stamp{margin:0 8px}
.storage .outline,.storage .primary,.search,.storage select{height:34px;background:white;border:1px solid #d7dfea;border-radius:8px;padding:0 12px;font-size:13px}
.storage button.primary{background:#215fc8;border:0;color:white}
.storage button.primary:hover:not(:disabled){background:#174ba2;color:white}
.block,.empty,.notice{background:white;border:1px solid #dfe6ef;border-radius:12px;padding:17px 20px;margin-bottom:16px;min-width:0;overflow-wrap:anywhere}
.hero{padding:20px;background:var(--panel)}
.identity{gap:12px}
.driveIcon{color:var(--accent)}
.capacity{text-align:right;margin-left:auto;color:#53647d;font-size:13px;white-space:nowrap}
.capacity b{font-size:27px;letter-spacing:-.8px;color:#162a44;font-weight:650}
.capacity small{margin-top:0}
.meter{height:12px;display:flex;background:#e9eef5;border-radius:6px;overflow:hidden;margin:20px 0 13px}
.legend{gap:8px 22px;color:#52657c;font-size:12px;flex-wrap:wrap}
.legend i{width:9px;height:9px;border-radius:3px}
.columns{display:grid;grid-template-columns:1fr 1.1fr;gap:16px}
.columns .block{padding-bottom:12px}
.storage .line{width:100%;gap:12px;min-height:41px;text-align:left;font-size:14px;font-weight:500}
.line+.line{border-top:1px solid #edf1f6}
.line span{margin-left:auto;color:#435775;white-space:nowrap;font-size:13px}
.line svg:last-child,td svg{color:#97a8bc;width:15px}
.storage .tip{min-height:69px}
.tip i{display:grid;place-items:center;background:color-mix(in srgb,currentColor 10%,white);height:36px;width:36px;flex:none;border-radius:11px}
.library{scroll-margin-top:18px}
.tools h3{margin:0 auto 0 0}
.tools h3 small{display:inline;margin-left:10px}
.search{color:#78889c;gap:6px}
.search input{width:128px}
.tableWrap{overflow:auto}
.storage table{width:100%;font-size:13px;text-align:left;white-space:nowrap;border-collapse:collapse}
.storage :is(td,th){text-align:left;border:0;border-bottom:1px solid #edf1f6;padding:12px 9px;color:#506077}
.storage th{font-size:12px;background:#f6f8fb;padding-block:9px;font-weight:500}
.storage :is(th,td):nth-last-child(2){text-align:right}
.storage td button{font-weight:500;color:#1c3555}
.storage tbody tr{cursor:pointer}
.storage tbody tr:hover{background:#f5f9ff}
.storage input[type=checkbox]{width:15px;height:15px;vertical-align:middle}
.storage td .PARTIAL{color:#a46408}
.storage td .FAILED,.notice{color:#ae3939}
.batch{background:#edf5ff;border-radius:8px;padding:10px 14px;margin:10px 0;justify-content:space-between;position:sticky;top:8px;z-index:1;color:#24579e}
.empty{display:grid;justify-items:center;gap:14px;padding:70px 20px;color:#677b94}
.storage dialog{width:min(480px,92vw);border:none;padding:24px;border-radius:16px;box-shadow:0 28px 90px #10244335;color:inherit;overflow-wrap:anywhere}
.storage dialog::backdrop{background:#10243c54;backdrop-filter:blur(3px)}
.storage dialog .tools{border-bottom:1px solid var(--edge);padding-bottom:14px}
.storage dialog h2{margin:18px 0 4px}
.cloudPreview{position:relative;height:180px;background:#112039;border-radius:10px;overflow:hidden;color:white;cursor:grab}
.cloudPreview :deep(canvas){width:100%;height:100%}
.cloudPreview :deep(output),.cloudPreview :deep(span){position:absolute;left:10px;bottom:8px;font-size:12px}
.storage dialog .line{font-family:Consolas,monospace}
@media(max-width:1040px){.columns{grid-template-columns:1fr;gap:0}.storage .block{padding:16px}.storage .tip{min-height:60px}.stamp{display:none}}
@media(max-width:650px){.identity{flex-wrap:wrap}.capacity{margin-left:0;text-align:left}.switch button{padding:7px 8px}.legend{gap:8px}.storage .tip{gap:7px}.tip small{display:none}.tools h3{width:100%}}
.storage .search input{padding:0;border:none;background:none;box-shadow:none;height:30px;font-size:13px}
.storage button[data-slot].danger{color:var(--danger)}
.storage>.tools{gap:14px}
</style>
