<script setup>
import Button from '../../shared/ui/Button.vue'
import {Crosshair, Move, Plus, Minus, RotateCcw} from '@lucide/vue'
defineProps({manual:Boolean,zoomOnly:Boolean})
const tool=defineModel('tool')
const emit=defineEmits(['fit','magnify'])
</script>

<template>
  <div class="mapZoom" role="group" aria-label="地图操作">
  <template v-if="!zoomOnly">
  <Button variant="ghost" size="icon-sm" id="pick" :hidden="manual" :aria-pressed="tool==='pick'" @click="tool='pick'"  title="选择目标" aria-label="选择目标"><Crosshair/></Button>
  <Button variant="ghost" size="icon-sm" id="pan" :aria-pressed="manual||tool==='pan'" @click="tool='pan'"  title="平移" aria-label="平移"><Move/></Button>
  </template>
  <slot/>
  <Button variant="ghost" size="icon-sm" id="plus" @click="emit('magnify',1.25)" title="放大" aria-label="放大"><Plus/></Button>
  <Button variant="ghost" size="icon-sm" id="minus" @click="emit('magnify',.8)" title="缩小" aria-label="缩小"><Minus/></Button>
  <Button variant="ghost" size="icon-sm" id="fit" @click="emit('fit')" title="视图复位" aria-label="视图复位"><RotateCcw/></Button>
  </div>
</template>
