<script setup>
import {computed} from 'vue'
import {kind,details} from './library.js'
import {SvgIcon} from '../../app/workspace.js'

const {item,items}=defineProps({item:Object,items:Array,linksOnly:Boolean})
defineEmits(['select'])
const facts=computed(()=>details(item))
const related=computed(()=>items.filter(r=>item.related?.includes(r.id)))
const params=computed(()=>Object.entries(item.params||{}).filter(([,v])=>v!=null))
const format=value=>typeof value==='object'?JSON.stringify(value):String(value)
const labels={gridSize:'网格边长 (格)',beams:'每帧激光束数',resolution:'分辨率 (m)',voxel:'体素 (m)',method:'方法',algorithm:'建图算法',floor:'地面高度',range:'量程',mode:'模式'}
</script>

<template>
  <p v-if="!linksOnly&&item.message&&(item.type==='activity'||item.type==='result')" class="runMessage" role="status">{{item.message}}</p>
  <div v-if="related.length||item.source||item.binding" class="relatedResources">
    <h3>关联资源 <small>{{ related.length }}</small></h3>
    <button v-for="r in related" :key="r.id" :disabled="!!r.deleted" :data-link="r.id"
      :title="r.name" @click="$emit('select',r.id)">
      <span>{{ r.deleted?'已回收':kind(r) }}</span><b>{{ r.name }}</b><SvgIcon v-if="!r.deleted" name="next" :size="14"/>
    </button>
    <p v-if="item.missingMap">原地图缺失，无法核对任务版本</p>
    <p v-if="item.source&&!related.some(r=>r.id===item.source)">原始资源不可用 · {{ item.source }}</p>
  </div>
  <dl v-if="!linksOnly" id="detailFields">
    <template v-for="(v,k) in facts.fields" :key="k">
      <dt>{{ k }}</dt><dd :title="String(v)">{{ v }}</dd>
    </template>
  </dl>
  <details v-if="!linksOnly&&facts.missing.length" class="resourceInfo">
    <summary>未记录的指标 · {{ facts.missing.length }}</summary>
    <div>{{ facts.missing.join('、') }}</div>
  </details>
  <details v-if="item.topicsList?.length" class="resourceInfo">
    <summary>传感器话题 · {{ item.topicsList.length }}</summary>
    <div v-for="(topic,i) in item.topicsList" :key="i">
      <b>{{ topic.name }}</b>　{{ topic.count?.toLocaleString()??'—' }} 条
      <small>{{ topic.type }}</small>
    </div>
  </details>
  <details v-if="params.length" class="resourceInfo">
    <summary>{{ item.type==='map'||item.mode==='mapping'?'建图参数':'记录参数' }}</summary>
    <dl><template v-for="[k,v] in params" :key="k"><dt>{{ labels[k]||k }}</dt><dd>{{ format(v) }}</dd></template></dl>
  </details>
  <details class="resourceInfo">
    <summary>资源标识与版本</summary>
    <div v-for="(v,k) in {资源编号:item.id,场景编号:item.sceneId,场景版本:item.sceneVersion,地图版本:item.version,原始数据:item.source,上版地图:item.parent,路线编号:item.routeId}" :key="k" v-show="v">
      <b>{{ k }}</b><small>{{ v }}</small>
    </div>
  </details>
</template>

<style scoped>
#localReview aside .runMessage,#resourceDetail .runMessage{color:var(--danger);overflow-wrap:anywhere;font-weight:500}
</style>
