<script setup>
import Button from '../../shared/ui/Button.vue'
import Input from '../../shared/ui/Input.vue'
import {ref,watch,onUnmounted} from 'vue'
import {gridResolution} from './scenes.js'
const props=defineProps({frame:Object,send:Function})
const emit=defineEmits(['extend'])
const rows=ref([]),error=ref(''),editing=ref(''),name=ref(''),remove=ref('')
let timer,version=0
onUnmounted(()=>{version++;clearTimeout(timer)})
async function load(){
  const ticket=++version
  clearTimeout(timer)
  try{
    const response=await fetch('/api/scene-maps')
    if(!response.ok)throw Error('无法读取地图')
    const items=(await response.json()).items.filter(m=>m.saved)
    if(ticket!==version)return
    rows.value=items
    if(items.some(m=>m.network?.pending))timer=setTimeout(load,2000)
  }catch(e){error.value=e.message}
}
watch(()=>[props.frame.scene,props.frame.mapId],load,{immediate:true})
const expanded=ref('')
async function thumbnail(canvas,id,overlay=false){
  if(!canvas||canvas.dataset.key===id)return
  canvas.dataset.key=id
  try{
    const response=await fetch('/api/scene-maps/'+id)
    const {w,h,cells,x,y,res,yaw=0,roads=[]}=await response.json()
    const bytes=atob(cells)
    canvas.width=w
    canvas.height=h
    const ctx=canvas.getContext('2d'),image=ctx.createImageData(w,h)
    const colors={0:[163,199,216,255],100:[255,255,255,255],255:[21,42,63,255]}
    for(let i=0;i<w*h;i++)image.data.set(colors[bytes.charCodeAt(i)],4*((h-1-Math.floor(i/w))*w+i%w))
    ctx.putImageData(image,0,0)
    if(overlay){
      ctx.strokeStyle='#ff6300'
      ctx.lineWidth=1.3
      const c=Math.cos(yaw),s=Math.sin(yaw)
      const pixel=([u,v])=>[((u-x)*c+(v-y)*s)/res,h-((v-y)*c-(u-x)*s)/res]
      for(const [a,b] of roads){
        ctx.beginPath()
        ctx.moveTo(...pixel(a))
        ctx.lineTo(...pixel(b))
        ctx.stroke()
      }
    }
  }catch{error.value='缩略图读取失败'}
}
async function change(op,mapId,network=false){
  error.value=''
  if(!await props.send(op,{mapId,mapFrame:'map',name:name.value,network}))return
  remove.value=editing.value=''
  await load()
}
</script>

<template>
  <div class="library">
    <small v-if="error">{{error}}</small>
    <p v-else-if="!rows.length">当前场景暂无地图</p>
    <section v-for="m in rows" :key="m.mapId" :class="{chosen:m.mapId===frame.mapId}">
      <div class="summary">
        <canvas :ref="el=>thumbnail(el,m.mapId)"/>
        <div><strong>{{m.name}}</strong><small>{{[m.algorithm,gridResolution(m.resolution)].filter(Boolean).join(' · ')}}</small></div>
      </div>
      <template v-if="m.network">
        <small v-if="m.network.ready">{{m.network.nodes}} 个节点 · {{m.network.roads}} 条道路 · {{m.network.revisits}} 处重访连接</small>
        <small v-if="m.network.error">{{m.network.error}}</small>
        <div>
          <small v-if="!m.network.available">未保存建图轨迹，仍可普通巡检</small>
          <Button size="sm" variant="outline" v-else :disabled="m.network.pending" @click="expanded='';change('regenerate_network',m.mapId)">
            {{m.network.pending?'正在生成…':m.network.ready?'重新生成路网':'从轨迹生成路网'}}
          </Button>
          <Button size="sm" variant="outline" v-if="m.network.ready" @click="expanded=expanded===m.mapId?'':m.mapId">{{expanded===m.mapId?'收起路网':'查看路网'}}</Button>
          <Button size="sm" variant="outline" v-if="m.network.ready" @click="change('load_map',m.mapId,true)">载入地图与路网</Button>
          <Button size="sm" variant="outline" v-if="frame.mapId===m.mapId && frame.networkActive" @click="change('load_map',m.mapId)">切回普通规划</Button>
        </div>
        <canvas v-if="expanded===m.mapId" class="roads" :ref="el=>thumbnail(el,m.mapId,true)"/>
      </template>
      <form v-if="editing===m.mapId" @submit.prevent="change('rename_map',m.mapId)">
        <Input aria-label="地图名称" v-model="name" maxlength="50" required/>
        <Button size="sm" type="submit">保存</Button><Button size="sm" variant="ghost" type="button" @click="editing=''">取消</Button>
      </form>
      <div v-else-if="remove===m.mapId">
        移入回收站？<Button size="sm" variant="outline" @click="change('delete_map',m.mapId)">确认删除</Button><Button size="sm" variant="ghost" @click="remove=''">取消</Button>
      </div>
      <template v-else>
        <div>
          <Button size="sm" variant="outline" v-if="frame.mapId!==m.mapId" @click="change('load_map',m.mapId)">载入查看</Button>
          <template v-else>
            <a href="/simulation#nav">{{frame.networkActive?'使用路网巡检':'使用此图巡检'}}</a>
            <Button size="sm" variant="outline" v-if="m.extendable" @click="emit('extend',m.mapId)">继续建图</Button>
          </template>
        </div>
        <div>
          <Button size="sm" variant="outline" @click="editing=m.mapId;name=m.name">重命名</Button>
          <Button size="sm" variant="outline" @click="remove=m.mapId">删除</Button>
        </div>
      </template>
    </section>
  </div>
</template>
<style scoped>
.library{display:grid;gap:10px;overflow:auto;max-height:48vh}
section{border:1px solid var(--edge);border-radius:10px;padding:10px}
section.chosen{border-color:var(--accent)}
section>div,form{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:6px}
.summary canvas{position:static!important;width:68px!important;height:58px!important;background:#152a3f;object-fit:contain;border-radius:5px}
.roads{position:static!important;width:100%!important;height:auto!important;background:#152a3f}
.summary div{flex:1;min-width:0;overflow-wrap:anywhere}
small{display:block;margin-top:4px;color:var(--muted)}
input{width:125px}
a{color:var(--accent)}
</style>
