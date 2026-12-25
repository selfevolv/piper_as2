<script setup>
import {computed,ref,shallowRef,watch} from 'vue'
import {sensorRequest} from '../../app/workspace.js'
import {gridResolution} from './scenes.js'

import MapChoice from '../../mapping/workspace/MapChoice.vue'

const props=defineProps({initializing:Boolean,scene:Object,mapName:String,version:String,state:String,registration:Object,resolution:Number})
const emit=defineEmits(['pick'])
const versions=shallowRef([]),error=ref(''),loading=ref(false)
const current=computed(()=>versions.value.find(m=>m.mapId===props.version))
const points=value=>(100*value).toFixed(1)
const matchDetails=computed(()=>{
  const search=props.registration?.search
  const info=['点云与地图的匹配分，满分 100，不代表定位成功概率。']
  if(search){
    info.push(search.recovered==null?'最近全局搜索最佳 '+points(search.best)+' 分':
      '与连续里程计一致的恢复位置 '+points(search.recovered)+' 分')
    info.push(search.alternative==null?'未找到其他位置候选':'其他位置最高 '+points(search.alternative)+' 分')
  }
  return info.join('\n')
})
const title=computed(()=>props.mapName||current.value?.name)

function label(name,id){
  const prefix=props.scene.name+' · '
  const short=name?.startsWith(prefix)?name.slice(prefix.length):name
  return short||'SLAM '+id.slice(0,7)
}
const date=new Intl.DateTimeFormat('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})
function details(item){
  const res=item.resolution??(item.mapId===props.version?props.resolution:null)
  const code=item.mapId.slice(0,7)
  return [item.created&&date.format(item.created),item.algorithm||'算法未记录',gridResolution(res),
    !item.name?.endsWith(code)&&code,item.saved===false&&'未保存'].filter(Boolean).join(' · ')
}
let revision=0
async function loadScene(){
  if(!props.scene)return
  const ticket=++revision
  loading.value=true
  try{
    const data=await sensorRequest('/api/scene-maps',undefined,5000)
    if(ticket!==revision)return
    if(data.scene!==props.scene.id)throw Error()
    versions.value=data.items.filter(m=>m.saved!==false)
    error.value=''
  }catch{
    if(ticket===revision){
      versions.value=[]
      error.value='读取失败，请重新展开地图列表'
    }
  }finally{if(ticket===revision)loading.value=false}
}
watch(()=>[props.scene?.id,props.version,props.mapName],()=>{
  versions.value=[]
  error.value=''
  loadScene()
},{immediate:true})
const summary=computed(()=>props.initializing?'\u00a0':props.version?label(title.value,props.version):'未选择地图')
const options=computed(()=>{
  const items=[{id:'@scene',label:summary.value,disabled:!props.version,detail:current.value&&details(current.value)}]
  for(const item of versions.value){
    if(item.mapId!==props.version)items.push({id:'@map/'+item.mapId,label:label(item.name,item.mapId),detail:details(item)})
  }
  if(!props.initializing&&(error.value||!props.version&&!versions.value.length))
    items.push({id:'',disabled:true,label:error.value||(loading.value?'正在读取…':'当前场景暂无兼容地图')})
  return items
})
function choose(id,name){
  if(id.startsWith('@map/'))emit('pick',{mapId:id.slice(5),name})
}
</script>

<template>
  <MapChoice inline value="@scene" :options="options" :summary="summary" :state="initializing?null:state"
             :title="[title,current&&details(current)].filter(Boolean).join(' · ')" @focus="loadScene" @choose="choose">
    <span v-if="state==='已定位'&&registration" :title="matchDetails"> · {{registration.score==null?'匹配重试中':'匹配 '+points(registration.score)+' 分'}}</span>
  </MapChoice>
</template>
