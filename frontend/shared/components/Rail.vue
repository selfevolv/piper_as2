<script setup>
import {inject,computed} from 'vue'
import {useRoute} from 'vue-router'
import {Gamepad2, ScanLine, Route, Database, ScanFace, Cpu, Settings2} from '@lucide/vue'
import {pageTitles} from '../../app/workspace.js'
import Button from '../ui/Button.vue'

const props = defineProps({active:String, standalone:Boolean})
const dashboard = props.standalone ? 'http://127.0.0.1:8765' : ''
const bench = inject('bench')
const route=useRoute()
const overview=computed(()=>route.name==='overview')
const items = [
  ['operate', Gamepad2], ['collect', ScanLine], ['map', Route],
  ['replay', Database], ['faces', ScanFace], ['orin', Cpu],
]
</script>
<template>
  <aside class="rail">
    <a class="platform-logo" :aria-current="overview?'page':null" :href="dashboard+'/?overview'" title="设备概览" aria-label="Unitree AS2">
      <svg viewBox="0 0 40 40"><path d="M5 27V12L20 3l15 9v16l-15 9-9-5V17l9-5 9 5v8l-9 5"/></svg>Unitree AS2
    </a>
    <nav aria-label="平台导航">
      <Button as="a" variant="ghost" v-for="[key,icon] in items" :key="key" :href="['orin','faces'].includes(key)&&bench.blocked?null:bench.links[key]"
           :aria-disabled="['orin','faces'].includes(key)&&!!bench.blocked||undefined"
           :target="standalone&&['orin','faces'].includes(key)?'_blank':undefined"
           :data-page="key" :title="pageTitles[key]" :aria-label="pageTitles[key]" :aria-current="!overview&&active===key?'page':null">
          <component :is="icon" aria-hidden="true"/>{{ pageTitles[key] }}
      </Button>
    </nav>
    <Button as="a" variant="ghost" class="preferences" :href="dashboard+'/?settings'" title="系统设置" aria-label="系统设置">
      <Settings2 aria-hidden="true"/>系统设置
    </Button>
  </aside>
</template>
